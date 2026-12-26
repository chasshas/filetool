"""한글 문서 기능 (rhwp)."""

from __future__ import annotations

import json
import os
import re
import sys
from functools import cache
from pathlib import Path

from filetool.core import config, formats
from filetool.core.context import Context, natural_key
from filetool.core.errors import FtError
from filetool.core.formats import ext_of
from filetool.core.process import find_tool, run_tool
from filetool.core.registry import Param, operation
from filetool.core.values import parse_pages

PASSWORD = Param("password", "password", "문서 암호", "암호가 걸린 문서일 때만")
PAGES = Param("pages", "pages", "쪽 범위", "예: 1-3,5,8- (비우면 전체)")


def rhwp(ctx: Context | None, *args, password: str | None = None, ok: tuple[int, ...] = (0,)) -> dict:
    """rhwp를 실행하고 JSON 결과를 돌려준다. 종료 코드는 결과의 'exit'에 담는다."""
    flags = ["--json", *(["--password-stdin"] if password else [])]
    words = list(args)
    split = words.index("--") if "--" in words else len(words)  # '--' 뒤는 옵션이 아니라 값으로 읽힌다
    cmd = [find_tool("rhwp"), *words[:split], *flags, *words[split:]]
    done = run_tool(ctx, cmd, stdin=f"{password}\n" if password else None, env=_font_env())
    if done.returncode not in ok:
        raise FtError(_explain(done.stderr, bool(password)))
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise FtError(f"rhwp의 결과를 읽을 수 없습니다: {done.stdout[:200]}") from None
    return result | {"exit": done.returncode}


@cache
def _font_env() -> dict[str, str]:
    # 글꼴이 없을 때 인터넷에서 받아오지 않게 한다. 모든 처리는 이 PC 안에서만 한다.
    settings = config.load()
    override = os.environ.get("FILETOOL_WEBFONTS")
    webfonts = override == "1" if override else settings.webfonts
    env = {} if webfonts else {"RHWP_WEBFONT_OFFLINE": "1"}
    # 한컴오피스 글꼴은 Windows에 설치되지 않고 한컴 폴더에만 있어서 따로 알려 준다.
    hnc = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Hnc"
    found = [*settings.font_folders, *hnc.glob("*/HOffice*/Shared/TTF/*")]
    mac = Path("/Applications/Hancom Office HWP.app/Contents/Resources/Hnc/Shared/TTF")
    if sys.platform == "darwin":
        found += mac.glob("*")
    folders = [str(p) for p in found if p.is_dir()]
    if folders and "RHWP_FONT_PATH" not in os.environ:
        env["RHWP_FONT_PATH"] = os.pathsep.join(folders)
    return env


def _explain(stderr: str, had_password: bool) -> str:
    lines = [s.strip() for s in stderr.splitlines() if s.strip() and not s.startswith(("수복:", "WARN", "LAYOUT_"))]
    text = " ".join(lines)
    if re.search("비밀번호|암호|password", text, re.I):
        return "문서 암호가 맞지 않습니다." if had_password else "암호가 걸린 문서입니다. 문서 암호를 넣어 주세요."
    errors = [s for s in lines if s.startswith("오류")]
    return " ".join(errors or lines[:3]).removeprefix("오류:").strip() or "한글 문서를 처리하지 못했습니다."


def page_count(src: Path, password: str | None = None) -> int:
    return rhwp(None, "info", src, password=password)["pageCount"]


@operation(
    "hwp", "to-pdf", "한글 → PDF", "한글 문서를 PDF로 바꿉니다. 한컴오피스가 없어도 됩니다.", formats.HWP,
    [
        Param(
            "mode", "choice", "방식", default="quality",
            choices={"quality": "모양 우선", "fast": "빠르게 (긴 문서용, 굵은 글씨가 얇아질 수 있음)"},
        ),
        PAGES, PASSWORD,
    ],
)
def to_pdf(ctx: Context, src: Path, mode: str, pages: str | None, password: str | None) -> None:
    out = ctx.out(src, "", "pdf")
    ctx.progress(0.1, "PDF로 그리는 중")
    args = ["export-pdf", src, "-o", out]
    result = None
    if mode == "fast":
        try:
            result = rhwp(ctx, *args, "--backend", "direct", password=password)
        except FtError as e:
            # 빠른 방식은 표현할 수 없는 도형을 만나면 거부한다. 그때는 원래 방식으로 그린다.
            if "pdfDiagnostic" not in str(e):
                raise
    result = result or rhwp(ctx, *args, password=password)
    if pages:
        from .pdf import LOCK, open_pdf

        with LOCK:
            with open_pdf(out) as doc:
                chosen = parse_pages(pages, doc.page_count, unique=True)
                doc.select(chosen)
                data = doc.tobytes(garbage=3, deflate=True)
            out.write_bytes(data)
    ctx.data["pages"] = len(chosen) if pages else result["pageCount"]
    _warn_fonts(ctx, result)


def _warn_fonts(ctx: Context, result: dict) -> None:
    found = result.get("fontEnvironment", {}).get("substitutions") or {}
    missing = {str(m).partition(":")[0] for m in result.get("nativeFontSupply", {}).get("unavailable") or []}
    if names := sorted(missing - set(found)):
        ctx.message = f"이 PC에 없는 글꼴은 비슷한 글꼴로 바꿨습니다: {', '.join(names)}"


@operation(
    "hwp", "to-images", "한글 → 이미지", "쪽마다 PNG 이미지로 저장합니다.", formats.HWP,
    [Param("dpi", "int", "해상도(dpi)", default=150, min=36, max=600), PAGES, PASSWORD], output="folder",
)
def to_images(ctx: Context, src: Path, dpi: int, pages: str | None, password: str | None) -> None:
    folder, work = ctx.out_folder(src, "이미지"), ctx.scratch(src)
    ctx.progress(0.1, "이미지로 그리는 중")
    result = rhwp(ctx, "export-png", src, "-o", work, "--dpi", dpi, password=password)
    wanted = set(parse_pages(pages or "all", result["pageCount"]))
    width = len(str(result["pageCount"]))
    for page in result["pages"]:
        if page["page"] in wanted:
            name = Path(page["path"].replace("\\", "/")).name
            (work / name).rename(folder / f"{src.stem}_{page['page'] + 1:0{width}}.png")


@operation(
    "hwp", "to-markdown", "한글 → Markdown", "본문과 표를 Markdown으로, 그림은 따로 저장합니다. AI에게 읽힐 때 좋습니다.",
    formats.HWP, [PASSWORD], output="folder",
)
def to_markdown(ctx: Context, src: Path, password: str | None) -> None:
    folder = ctx.out_folder(src, "markdown")
    result = rhwp(ctx, "export-markdown", src, "-o", folder, password=password)
    parts = []
    for path in sorted(folder.glob("*.md"), key=lambda p: natural_key(p.name)):
        parts.append(path.read_text(encoding="utf-8").strip())
        path.unlink()
    text = re.sub(r"\n\s*\n(\s*\n)+", "\n\n", "\n\n".join(filter(None, parts)))
    (folder / f"{src.stem}.md").write_text(text + "\n", encoding="utf-8")
    ctx.data |= {"pages": result["pageCount"], "images": result["imageCount"]}


def read_text(src: Path, password: str | None = None, ctx: Context | None = None) -> list[str]:
    return [p["text"].rstrip() for p in rhwp(ctx, "export-text", src, password=password)["pages"]]


@operation("hwp", "to-text", "텍스트 추출", "한글 문서의 글자만 텍스트 파일로 뽑습니다.", formats.HWP, [PAGES, PASSWORD])
def to_text(ctx: Context, src: Path, pages: str | None, password: str | None) -> None:
    texts = read_text(src, password, ctx)
    chosen = [texts[i] for i in parse_pages(pages or "all", len(texts), unique=True)]
    ctx.out(src, "", "txt").write_text("\n\n".join(chosen) + "\n", encoding="utf-8")


def _convert(ctx: Context, command: str, src: Path, ext: str, password: str | None) -> None:
    same = ext_of(src) == ext
    result = rhwp(
        ctx, command, src, ctx.out(src, "변환" if same else "", ext), "--verify", password=password, ok=(0, 3)
    )
    if result["exit"] == 3:
        count = (result.get("verify") or {}).get("diffCount")
        ctx.message = f"저장은 됐지만 원본과 다른 곳이 {count}군데 있습니다. 결과를 확인해 주세요."
        ctx.data["differences"] = count


@operation("hwp", "to-hwpx", "HWP → HWPX", "HWP를 새 형식인 HWPX로 바꿉니다.", formats.HWP, [PASSWORD])
def to_hwpx(ctx: Context, src: Path, password: str | None) -> None:
    _convert(ctx, "export-hwpx", src, "hwpx", password)


@operation("hwp", "to-hwp", "HWPX → HWP", "HWPX를 HWP로 바꿉니다. 배포용 문서는 편집할 수 있게 됩니다.", formats.HWP, [PASSWORD])
def to_hwp(ctx: Context, src: Path, password: str | None) -> None:
    _convert(ctx, "convert", src, "hwp", password)


@operation(
    "hwp", "from-pdf", "PDF → 한글", "PDF를 편집할 수 있는 한글 문서로 바꿉니다. 배치가 원본과 조금 다를 수 있습니다.",
    formats.PDF,
    [
        Param("format", "choice", "저장 형식", default="hwpx", choices={"hwpx": "HWPX", "hwp": "HWP"}),
        Param(
            "layout", "choice", "배치", default="fidelity",
            choices={"fidelity": "모양 우선 (글상자에 고정)", "editable": "편집 우선 (본문이 이어짐)"},
        ),
        PAGES,
        Param("password", "password", "PDF 암호", "암호가 걸린 PDF일 때만"),
    ],
)
def from_pdf(ctx: Context, src: Path, format: str, layout: str, pages: str | None, password: str | None) -> None:
    ext = ctx.requested_ext if ctx.requested_ext in formats.HWP else format
    args = ["import-pdf", src, ctx.out(src, "", ext), "--layout", layout]
    if pages:
        from .pdf import info

        order = sorted(set(parse_pages(pages, info(src).get("pages") or 10**6)))
        args += ["--source-pages", ",".join(map(str, order))]
    ctx.progress(0.1, "PDF를 읽는 중")
    ctx.data["pages"] = rhwp(ctx, *args, password=password)["pageCount"]


def _fields(src: Path, password: str | None = None, ctx: Context | None = None) -> list[dict]:
    """채울 수 있는 누름틀. 같은 이름이 여러 번 나오면 count로 알린다."""
    found: dict[str, dict] = {}
    for f in rhwp(ctx, "fields", src, password=password)["fields"]:
        if f["fieldType"] != "ClickHere" or not f["name"]:
            continue
        if f["name"] in found:
            found[f["name"]]["count"] += 1
        else:
            found[f["name"]] = {"name": f["name"], "guide": f["guide"], "value": f["value"], "count": 1}
    return list(found.values())


@operation("hwp", "fields", "누름틀 보기", "서식 문서에 어떤 빈칸(누름틀)이 있는지 보여 줍니다.", formats.HWP, [PASSWORD], output="data")
def fields(ctx: Context, src: Path, password: str | None) -> None:
    ctx.data["fields"] = _fields(src, password, ctx)
    ctx.message = f"누름틀 {len(ctx.data['fields'])}개"


@operation(
    "hwp", "fill", "누름틀 채우기", "서식 문서의 빈칸(누름틀)에 값을 넣습니다.", formats.HWP,
    [
        Param("values", "map", "채울 값", '{"누름틀 이름": "값"}. 같은 이름이 여럿이면 "이름[0]", "이름[1]"로 구분', required=True),
        PASSWORD,
    ],
)
def fill(ctx: Context, src: Path, values: dict[str, str], password: str | None) -> None:
    data = ctx.scratch(src) / "values.json"
    data.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
    out = ctx.out(src, "작성", ext_of(src))
    result = rhwp(ctx, "edit", "fill-fields", src, "--data", f"@{data}", "-o", out, password=password)
    missing = [m if isinstance(m, str) else m.get("name", str(m)) for m in result.get("notFound") or []]
    if missing:
        raise FtError(f"문서에 없는 누름틀입니다: {', '.join(missing)}")
    ctx.message = f"{len(values)}개를 채웠습니다."


@operation(
    "hwp", "search", "문서에서 찾기", "글자가 몇 쪽 어디에 있는지 찾습니다.", formats.HWP,
    [
        Param("query", "text", "찾을 글자", required=True),
        Param("ignore_case", "bool", "대소문자 구분 안 함", default=True),
        PASSWORD,
    ],
    output="data",
)
def search(ctx: Context, src: Path, query: str, ignore_case: bool, password: str | None) -> None:
    flags = ["--ignore-case"] if ignore_case else []
    result = rhwp(ctx, "search", src, "--limit", 500, *flags, "--", query, password=password)
    ctx.data["count"] = result["totalMatchCount"]
    ctx.data["matches"] = [{"page": m["page"] + 1, "text": m["context"]} for m in result["matches"]]
    ctx.message = f"{result['totalMatchCount']}곳에서 찾았습니다."


@operation(
    "hwp", "replace", "글자 바꾸기", "본문과 표 안의 글자를 한꺼번에 바꿉니다.", formats.HWP,
    [
        Param("find", "text", "찾을 글자", required=True),
        Param("replace", "text", "바꿀 글자", "비우면 지웁니다", default=""),
        Param("ignore_case", "bool", "대소문자 구분 안 함", default=False),
        PASSWORD,
    ],
)
def replace(ctx: Context, src: Path, find: str, replace: str, ignore_case: bool, password: str | None) -> None:
    out = ctx.out(src, "바꿈", ext_of(src))
    flags = ["--ignore-case"] if ignore_case else []
    args = ["edit", "replace-text", src, "--find", find, "--replace", replace, "-o", out, *flags]
    count = rhwp(ctx, *args, password=password)["replacedCount"]
    if not count:
        raise FtError(f"문서에 '{find}'이(가) 없습니다.")
    ctx.data["count"] = count
    ctx.message = f"{count}곳을 바꿨습니다."


@operation(
    "hwp", "tables-to-csv", "표 → CSV", "문서 안의 표를 엑셀에서 열리는 CSV로 뽑습니다.", formats.HWP, output="folder",
)
def tables_to_csv(ctx: Context, src: Path) -> None:
    folder, work = ctx.out_folder(src, "표"), ctx.scratch(src)
    tables = rhwp(ctx, "table-to-csv", src, "-o", work, "--bom")["tables"]
    if not tables:
        raise FtError("문서에 표가 없습니다.")
    for table in tables:
        name = Path(table["output"].replace("\\", "/")).name
        (work / name).rename(folder / f"{src.stem}_표{table['index'] + 1}.csv")
    ctx.data["tables"] = [{"number": t["index"] + 1, "rows": t["rowCount"], "columns": t["colCount"]} for t in tables]


@operation(
    "hwp", "csv-to-table", "CSV → 표", "CSV 내용으로 문서 안의 표를 채웁니다. 행과 열 수가 표와 같아야 합니다.", formats.HWP,
    [
        Param("csv", "path", "CSV 파일", required=True),
        Param("table", "int", "표 번호", "'표 → CSV'로 뽑은 파일 이름의 번호", default=1, min=1),
    ],
)
def csv_to_table(ctx: Context, src: Path, csv: Path, table: int) -> None:
    from .files import _decode

    text, _ = _decode(csv.read_bytes(), "auto")  # 엑셀이 저장한 EUC-KR CSV도 받는다
    clean = ctx.scratch(src) / "table.csv"
    clean.write_bytes(text.removeprefix("\ufeff").encode())
    out = ctx.out(src, "표채움", ext_of(src))
    result = rhwp(ctx, "csv-to-table", src, "--csv", clean, "--table", table - 1, "-o", out, ok=(0, 2))
    if result["exit"]:
        raise FtError(f"CSV의 행·열 수가 {table}번 표와 맞지 않습니다: {json.dumps(result.get('invalid'), ensure_ascii=False)}")


@operation(
    "hwp", "extract-pages", "쪽 뽑기", "이어진 쪽만 남겨 새 문서로 저장합니다. 문단 단위로 잘려 쪽수가 조금 다를 수 있습니다.",
    formats.HWP, [Param("pages", "pages", "남길 쪽", "예: 3-5", required=True), PASSWORD],
)
def extract_pages(ctx: Context, src: Path, pages: str, password: str | None) -> None:
    chosen = parse_pages(pages, page_count(src, password))
    first, last = chosen[0], chosen[-1]
    if chosen != list(range(first, last + 1)):
        raise FtError("한글 문서는 이어진 쪽만 뽑을 수 있습니다. 예: 3-5")
    out = ctx.out(src, f"{first + 1}-{last + 1}쪽", ext_of(src))
    rhwp(ctx, "extract-pages", src, out, "--from", first + 1, "--to", last + 1, password=password)


def render_page(src: Path, index: int, max_side: int) -> bytes:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="filetool-") as tmp:
        # A4 긴 변(297mm)을 기준으로 해상도를 고른다.
        dpi = min(300, max(48, round(max_side / 11.7)))
        result = rhwp(None, "export-png", src, "-o", tmp, "--dpi", dpi, "-p", index)
        return (Path(tmp) / Path(result["pages"][0]["path"].replace("\\", "/")).name).read_bytes()


def info(path: Path) -> dict:
    raw = rhwp(None, "info", path)
    result = {"pages": raw["pageCount"], "format": raw["format"], "title": raw.get("title")}
    return result | {"fonts": sorted(set(raw.get("fonts", [])))}
