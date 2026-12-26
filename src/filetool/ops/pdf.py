"""PDF 기능 (PyMuPDF)."""

from __future__ import annotations

import functools
import math
import os
import re
import shutil
import sys
import threading
from pathlib import Path

import pymupdf

from filetool.core import formats
from filetool.core.context import Context
from filetool.core.errors import FtError
from filetool.core.registry import Param, operation
from filetool.core.values import format_size, parse_pages

# PyMuPDF는 여러 스레드에서 동시에 쓸 수 없다. PDF를 여는 모든 곳에서 이 잠금을 잡는다.
LOCK = threading.RLock()
pymupdf.TOOLS.mupdf_display_errors(False)

PAGES = Param("pages", "pages", "쪽 범위", "예: 1-3,5,8- (비우면 전체)")


def locked(func):
    @functools.wraps(func)
    def wrapper(*args, **kw):
        with LOCK:
            return func(*args, **kw)

    return wrapper


def open_pdf(path: Path) -> pymupdf.Document:
    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception:
        raise FtError(f"PDF를 열 수 없습니다. 파일이 손상되었거나 PDF가 아닙니다: {path.name}") from None
    if doc.needs_pass:
        doc.close()
        raise FtError(f"암호가 걸린 PDF입니다. 먼저 '암호 해제'로 암호를 풀어 주세요: {path.name}")
    if doc.page_count == 0:
        doc.close()
        raise FtError(f"쪽이 없는 PDF입니다: {path.name}")
    return doc


def save(doc: pymupdf.Document, path: Path, **kw) -> None:
    options = {"garbage": 3, "deflate": True, "use_objstms": 1} | kw
    doc.save(path, **options)


@operation(
    "pdf", "merge", "PDF 병합", "여러 PDF를 넣은 순서대로 하나로 합칩니다.", formats.PDF,
    [Param("bookmarks", "bool", "파일 이름으로 책갈피 만들기", default=True)],
    mode="many", min_files=2,
)
@locked
def merge(ctx: Context, srcs: list[Path], bookmarks: bool) -> None:
    toc: list[list] = []
    with pymupdf.open() as result:
        for i, src in enumerate(srcs):
            ctx.progress(i / len(srcs), src.name)
            with open_pdf(src) as doc:
                start = result.page_count
                result.insert_pdf(doc, final=i == len(srcs) - 1)
                base = 1 if bookmarks else 0
                if bookmarks:
                    toc.append([1, src.stem, start + 1])
                toc += [[lvl + base, title, max(page, 1) + start] for lvl, title, page, *_ in doc.get_toc()]
        if toc:
            result.set_toc(toc)
        ctx.data["pages"] = result.page_count
        save(result, ctx.out(srcs[0], "합본", "pdf"))


@operation(
    "pdf", "split", "PDF 나누기", "PDF를 여러 파일로 나눕니다. 범위를 주면 범위마다, 아니면 정한 쪽수마다 나눕니다.",
    formats.PDF,
    [
        Param("every", "int", "몇 쪽마다", "범위를 비웠을 때 쓰는 값", default=1, min=1),
        Param("ranges", "text", "나눌 범위", "쉼표로 구분한 범위마다 파일 하나. 예: 1-3,4-10,11-"),
    ],
    output="folder",
)
@locked
def split(ctx: Context, src: Path, every: int, ranges: str | None) -> None:
    with open_pdf(src) as doc:
        n = doc.page_count
        if ranges:
            groups = [parse_pages(part, n) for part in ranges.split(",")]
        else:
            groups = [list(range(i, min(i + every, n))) for i in range(0, n, every)]
        folder = ctx.out_folder(src, "나눔")
        width = len(str(n))
        for i, pages in enumerate(groups):
            ctx.progress(i / len(groups))
            first, last = pages[0] + 1, pages[-1] + 1
            name = f"{first:0{width}}" if first == last else f"{first:0{width}}-{last:0{width}}"
            path = folder / f"{src.stem}_{name}.pdf"
            if path.exists():
                path = folder / f"{src.stem}_{name}_{i + 1}.pdf"
            with pymupdf.open() as part:
                if pages == list(range(pages[0], pages[-1] + 1)):
                    part.insert_pdf(doc, from_page=pages[0], to_page=pages[-1])
                else:
                    for p in pages:
                        part.insert_pdf(doc, from_page=p, to_page=p)
                save(part, path)


def parse_rotations(spec: str | None, count: int) -> dict[int, int]:
    """'2:90,5-6:180' → {1: 90, 4: 180, 5: 180}. 번호는 원본 쪽 기준."""
    result: dict[int, int] = {}
    for part in (spec or "").split(","):
        if not part.strip():
            continue
        m = re.fullmatch(r"\s*([\d\-]+|last|all)\s*:\s*(-?\d+)\s*", part)
        if not m or int(m[2]) % 90:
            raise FtError(f"회전 표기를 알 수 없습니다: {part} (예: 2:90,5-6:180)")
        for page in parse_pages(m[1], count):
            result[page] = int(m[2]) % 360
    return result


@operation(
    "pdf", "organize", "쪽 정리", "쪽 순서를 바꾸고, 필요한 쪽만 뽑고, 쪽마다 회전합니다. 적은 순서대로 남습니다.",
    formats.PDF,
    [
        Param("pages", "pages", "남길 쪽과 순서", "예: 3,1,2,5- (적지 않은 쪽은 빠집니다)"),
        Param("rotate", "text", "회전", "원본쪽:각도. 예: 2:90,5-6:180"),
    ],
)
@locked
def organize(ctx: Context, src: Path, pages: str | None, rotate: str | None) -> None:
    with open_pdf(src) as doc:
        order = parse_pages(pages or "all", doc.page_count)
        rotations = parse_rotations(rotate, doc.page_count)
        if order == list(range(doc.page_count)) and not rotations:
            raise FtError("바꿀 내용이 없습니다. 남길 쪽이나 회전을 정해 주세요.")
        for index, angle in rotations.items():
            page = doc[index]
            page.set_rotation((page.rotation + angle) % 360)
        doc.select(order)
        ctx.data["pages"] = doc.page_count
        save(doc, ctx.out(src, "정리", "pdf"))


@operation(
    "pdf", "delete", "쪽 삭제", "지정한 쪽을 지웁니다.", formats.PDF,
    [Param("pages", "pages", "지울 쪽", "예: 2,5-7", required=True)],
)
@locked
def delete(ctx: Context, src: Path, pages: str) -> None:
    with open_pdf(src) as doc:
        drop = set(parse_pages(pages, doc.page_count))
        keep = [i for i in range(doc.page_count) if i not in drop]
        if not keep:
            raise FtError("모든 쪽을 지울 수는 없습니다.")
        doc.select(keep)
        ctx.data["pages"] = doc.page_count
        save(doc, ctx.out(src, "삭제", "pdf"))


@operation(
    "pdf", "rotate", "쪽 회전", "쪽을 시계 방향으로 돌립니다.", formats.PDF,
    [
        Param("angle", "choice", "각도", default="90", choices={"90": "오른쪽 90°", "180": "180°", "270": "왼쪽 90°"}),
        PAGES,
    ],
)
@locked
def rotate(ctx: Context, src: Path, angle: str, pages: str | None) -> None:
    with open_pdf(src) as doc:
        for i in parse_pages(pages or "all", doc.page_count, unique=True):
            page = doc[i]
            page.set_rotation((page.rotation + int(angle)) % 360)
        save(doc, ctx.out(src, "회전", "pdf"))


_LEVELS = {"light": (200, 85), "normal": (150, 75), "strong": (96, 60)}


@operation(
    "pdf", "compress", "PDF 압축", "큰 이미지를 줄이고 필요 없는 데이터를 정리합니다.", formats.PDF,
    [
        Param(
            "level", "choice", "압축 정도", default="normal",
            choices={"light": "약하게 (200dpi)", "normal": "보통 (150dpi)", "strong": "강하게 (96dpi)"},
        )
    ],
)
@locked
def compress(ctx: Context, src: Path, level: str) -> None:
    dpi, quality = _LEVELS[level]
    before = src.stat().st_size
    out = ctx.out(src, "압축", "pdf")
    with open_pdf(src) as doc:
        ctx.progress(0.1, "이미지 줄이는 중")
        doc.rewrite_images(dpi_threshold=dpi + 10, dpi_target=dpi, quality=quality)
        ctx.progress(0.7, "정리하는 중")
        doc.subset_fonts()
        save(doc, out, garbage=4, deflate_images=True, deflate_fonts=True)
    after = out.stat().st_size
    if after >= before:
        shutil.copyfile(src, out)
        after = before
        ctx.message = "이미 충분히 작아서 더 줄지 않았습니다."
    else:
        ctx.message = f"{format_size(before)} → {format_size(after)} ({100 - after * 100 / before:.0f}% 감소)"
    ctx.data |= {"before": before, "after": after}


@operation(
    "pdf", "to-images", "PDF → 이미지", "쪽마다 이미지 파일로 저장합니다.", formats.PDF,
    [
        Param("format", "choice", "형식", default="png", choices={"png": "PNG", "jpg": "JPG"}),
        Param("dpi", "int", "해상도(dpi)", default=150, min=36, max=600),
        PAGES,
    ],
    output="folder",
)
@locked
def to_images(ctx: Context, src: Path, format: str, dpi: int, pages: str | None) -> None:
    with open_pdf(src) as doc:
        targets = parse_pages(pages or "all", doc.page_count, unique=True)
        folder = ctx.out_folder(src, "이미지")
        width = len(str(doc.page_count))
        for i, index in enumerate(targets):
            ctx.progress(i / len(targets), f"{index + 1}쪽")
            pix = doc[index].get_pixmap(dpi=dpi, alpha=False)
            path = folder / f"{src.stem}_{index + 1:0{width}}.{format}"
            pix.save(path, **({"jpg_quality": 90} if format == "jpg" else {}))


@operation(
    "pdf", "from-images", "이미지 → PDF", "이미지를 넣은 순서대로 한 PDF로 묶습니다.", formats.IMAGE,
    [
        Param(
            "size", "choice", "쪽 크기", default="a4",
            choices={"a4": "A4에 맞춤 (방향 자동)", "image": "이미지 크기 그대로"},
        ),
        Param("margin", "int", "여백(mm)", "A4일 때만 씁니다", default=0, min=0, max=80),
    ],
    mode="many",
)
@locked
def from_images(ctx: Context, srcs: list[Path], size: str, margin: int) -> None:
    from .image import pdf_ready

    with pymupdf.open() as doc:
        for i, src in enumerate(srcs):
            ctx.progress(i / len(srcs), src.name)
            for data, width, height, dpi in pdf_ready(src):
                if size == "image":
                    w, h = width * 72 / dpi, height * 72 / dpi
                    box = pymupdf.Rect(0, 0, w, h)
                else:
                    w, h = (595.28, 841.89) if height >= width else (841.89, 595.28)
                    gap = margin * 72 / 25.4
                    box = pymupdf.Rect(gap, gap, w - gap, h - gap)
                doc.new_page(width=w, height=h).insert_image(box, stream=data, keep_proportion=True)
        ctx.data["pages"] = doc.page_count
        save(doc, ctx.out(srcs[0], "", "pdf"))


@operation(
    "pdf", "to-text", "텍스트 추출", "PDF 안의 글자를 텍스트 파일로 뽑습니다.", formats.PDF, [PAGES],
)
@locked
def to_text(ctx: Context, src: Path, pages: str | None) -> None:
    with open_pdf(src) as doc:
        targets = parse_pages(pages or "all", doc.page_count, unique=True)
        texts = []
        for i, index in enumerate(targets):
            ctx.progress(i / len(targets))
            texts.append(doc[index].get_text(sort=True).rstrip())
    if not any(t.strip() for t in texts):
        raise FtError("글자 정보가 없는 PDF입니다. 스캔한 문서라면 글자 인식(OCR)이 필요합니다.")
    ctx.out(src, "", "txt").write_text("\n\n".join(texts) + "\n", encoding="utf-8")


@operation(
    "pdf", "encrypt", "암호 설정", "PDF를 열 때 암호를 묻게 합니다 (AES-256).", formats.PDF,
    [
        Param("password", "password", "열기 암호", required=True),
        Param("allow_print", "bool", "인쇄 허용", default=True),
        Param("allow_copy", "bool", "내용 복사 허용", default=True),
    ],
)
@locked
def encrypt(ctx: Context, src: Path, password: str, allow_print: bool, allow_copy: bool) -> None:
    if len(password.encode()) > 127:
        raise FtError("암호가 너무 깁니다.")
    permissions = pymupdf.PDF_PERM_ACCESSIBILITY
    if allow_print:
        permissions |= pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ
    if allow_copy:
        permissions |= pymupdf.PDF_PERM_COPY
    if allow_print and allow_copy:
        permissions = -1
    with open_pdf(src) as doc:
        # 인쇄·복사 제한은 열기 암호와 소유자 암호가 다를 때만 효력이 있다.
        owner = password if permissions == -1 else os.urandom(16).hex()
        save(
            doc, ctx.out(src, "암호", "pdf"), encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=password, owner_pw=owner, permissions=permissions,
        )


@operation(
    "pdf", "decrypt", "암호 해제", "암호를 알고 있는 PDF의 암호를 없앱니다.", formats.PDF,
    [Param("password", "password", "현재 암호", required=True)],
)
@locked
def decrypt(ctx: Context, src: Path, password: str) -> None:
    try:
        doc = pymupdf.open(src, filetype="pdf")
    except Exception:
        raise FtError(f"PDF를 열 수 없습니다: {src.name}") from None
    with doc:
        if not doc.is_encrypted and doc.permissions in (-1, -4):
            raise FtError("암호가 걸려 있지 않은 PDF입니다.")
        opened_freely = not doc.needs_pass
        level = doc.authenticate(password)
        if not level or (opened_freely and not level & 4):
            raise FtError("암호가 맞지 않습니다.")
        save(doc, ctx.out(src, "해제", "pdf"), encryption=pymupdf.PDF_ENCRYPT_NONE)


def _font() -> pymupdf.Font:
    if sys.platform == "darwin":
        found = Path("/System/Library/Fonts/AppleSDGothicNeo.ttc")
    else:
        found = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "malgun.ttf"
    return pymupdf.Font(fontfile=str(found)) if found.is_file() else pymupdf.Font("cjk")


def _text_page(doc: pymupdf.Document, font, text: str, size: float, color, opacity: float) -> None:
    """글자 크기에 딱 맞는 쪽 하나를 만든다. 이 쪽을 도장처럼 다른 PDF에 찍는다."""
    height = (font.ascender - font.descender) * size
    page = doc.new_page(width=font.text_length(text, size), height=height)
    writer = pymupdf.TextWriter(page.rect, opacity=opacity, color=[c / 255 for c in color])
    writer.append((0, font.ascender * size), text, font=font, fontsize=size)
    writer.write_text(page)


def _put(page, stamp: pymupdf.Document, number: int, center: pymupdf.Point, scale: float = 1, angle: float = 0) -> None:
    """눈에 보이는 좌표 기준으로 도장을 찍는다. 회전하거나 여백을 잘라 낸 쪽에서도 똑바로 놓인다."""
    size, rotation = stamp[number].rect, page.rotation
    turn = angle + rotation
    c, s = abs(math.cos(math.radians(turn))), abs(math.sin(math.radians(turn)))
    half_w = (size.width * c + size.height * s) * scale / 2
    half_h = (size.width * s + size.height * c) * scale / 2
    # PyMuPDF의 좌표 변환은 회전과 여백 자르기가 겹치면 어긋난다. 회전을 잠시 풀고 직접 계산한다.
    page.set_rotation(0)
    w, h = page.rect.width, page.rect.height
    x, y = center
    x, y = {0: (x, y), 90: (y, h - x), 180: (w - x, h - y), 270: (w - y, x)}[rotation]
    page.show_pdf_page(pymupdf.Rect(x - half_w, y - half_h, x + half_w, y + half_h), stamp, number, rotate=turn)
    page.set_rotation(rotation)


@operation(
    "pdf", "watermark", "워터마크", "쪽마다 글자나 이미지를 옅게 넣습니다.", formats.PDF,
    [
        Param("text", "text", "글자", "글자나 이미지 중 하나를 정합니다"),
        Param("image", "path", "이미지 파일"),
        Param("opacity", "int", "진하기(%)", default=20, min=1, max=100),
        Param("angle", "int", "기울기(°)", "글자에만 씁니다", default=45, min=-180, max=180),
        Param("scale", "int", "크기(쪽 너비의 %)", default=60, min=5, max=100),
        Param("color", "color", "글자 색", default=(128, 128, 128)),
        PAGES,
    ],
)
@locked
def watermark(ctx, src: Path, text, image, opacity: int, angle: int, scale: int, color, pages) -> None:
    if bool(text) == bool(image):
        raise FtError("글자와 이미지 중 하나만 정해 주세요.")
    with pymupdf.open() as stamp, open_pdf(src) as doc:
        if text:
            _text_page(stamp, _font(), text, 100, color, opacity / 100)
            stamp.subset_fonts()
        else:
            from .image import watermark_png

            data, ratio = watermark_png(image, opacity)
            page = stamp.new_page(width=1000, height=1000 * ratio)
            page.insert_image(page.rect, stream=data)
        targets = parse_pages(pages or "all", doc.page_count, unique=True)
        for i, index in enumerate(targets):
            ctx.progress(i / len(targets))
            page = doc[index]
            size = page.rect.width * scale / 100 / stamp[0].rect.width
            _put(page, stamp, 0, (page.rect.tl + page.rect.br) / 2, size, angle if text else 0)
        save(doc, ctx.out(src, "워터마크", "pdf"))


_POSITIONS = {
    "bottom-center": "아래 가운데", "bottom-right": "아래 오른쪽", "bottom-left": "아래 왼쪽",
    "top-center": "위 가운데", "top-right": "위 오른쪽", "top-left": "위 왼쪽",
}


@operation(
    "pdf", "page-numbers", "쪽번호 넣기", "쪽마다 번호를 넣습니다.", formats.PDF,
    [
        Param("format", "text", "모양", "{n}은 번호, {total}은 전체 쪽수", default="{n}"),
        Param("position", "choice", "위치", default="bottom-center", choices=_POSITIONS),
        Param("start", "int", "시작 번호", default=1, min=0),
        Param("size", "int", "글자 크기", default=10, min=4, max=72),
        PAGES,
    ],
)
@locked
def page_numbers(ctx, src: Path, format: str, position: str, start: int, size: int, pages) -> None:
    if "{n}" not in format:
        raise FtError("모양에는 {n}이 들어가야 합니다. 예: {n} / {total}")
    vertical, horizontal = position.split("-")
    with pymupdf.open() as stamp, open_pdf(src) as doc:
        targets = parse_pages(pages or "all", doc.page_count, unique=True)
        last, font = start + len(targets) - 1, _font()
        for i in range(len(targets)):
            label = format.replace("{n}", str(start + i)).replace("{total}", str(last))
            _text_page(stamp, font, label, size, (0, 0, 0), 1)
        stamp.subset_fonts()
        for i, index in enumerate(targets):
            ctx.progress(i / len(targets))
            page, half = doc[index], stamp[i].rect.width / 2
            r = page.rect
            x = {"center": (r.x0 + r.x1) / 2, "left": r.x0 + 36 + half, "right": r.x1 - 36 - half}[horizontal]
            y = r.y1 - 28 if vertical == "bottom" else r.y0 + 28
            _put(page, stamp, i, pymupdf.Point(x, y))
        save(doc, ctx.out(src, "쪽번호", "pdf"))


@locked
def render_page(path: Path, index: int, max_side: int) -> bytes:
    with open_pdf(path) as doc:
        if not 0 <= index < doc.page_count:
            raise FtError(f"{index + 1}쪽은 없습니다.")
        page = doc[index]
        zoom = max_side / max(page.rect.width, page.rect.height)
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


@locked
def info(path: Path) -> dict:
    doc = pymupdf.open(path, filetype="pdf")
    with doc:
        if doc.needs_pass:
            return {"encrypted": True}
        rect = doc[0].rect
        meta = {k: v for k, v in (doc.metadata or {}).items() if k in ("title", "author") and v}
        return {
            "pages": doc.page_count,
            "page_size_mm": [round(rect.width * 25.4 / 72), round(rect.height * 25.4 / 72)],
            "encrypted": False,
            **meta,
        }
