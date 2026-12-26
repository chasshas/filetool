"""압축·이름 변경·해시·글자 인코딩."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tarfile
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from filetool.core import config, formats
from filetool.core.context import Context, natural_key, rename_exclusive
from filetool.core.errors import FtError
from filetool.core.formats import ext_of
from filetool.core.process import find_tool, run_tool
from filetool.core.registry import Param, operation

STATE = config.home()
CHUNK = 1 << 20


def _walk(paths: list[Path]):
    """(실제 경로, 압축 파일 안의 이름). 작업용 임시 폴더는 뺀다."""
    for path in paths:
        if path.is_file():
            yield path, path.name
            continue
        empty = True
        for root, dirs, names in os.walk(path):
            dirs[:] = sorted((d for d in dirs if not d.startswith(".filetool-")), key=natural_key)
            for name in sorted(names, key=natural_key):
                file, empty = Path(root) / name, False
                yield file, (Path(path.name) / file.relative_to(path)).as_posix()
        if empty:
            yield path, path.name + "/"


@operation(
    "files", "compress", "압축하기", "파일과 폴더를 ZIP이나 7Z로 묶습니다.", (),
    [
        Param("format", "choice", "형식", "비우면 저장할 이름의 확장자, 그것도 없으면 ZIP", choices={"zip": "ZIP", "7z": "7Z"}),
        Param("password", "password", "암호", "정하면 AES-256으로 잠급니다"),
    ],
    mode="many",
)
def compress(ctx: Context, srcs: list[Path], format: str | None, password: str | None) -> None:
    ext = format or (ctx.requested_ext if ctx.requested_ext in ("zip", "7z") else "zip")
    if ext == "zip" and password and not password.isascii():
        raise FtError("ZIP 암호에는 영문·숫자·기호만 쓸 수 있습니다. 한글 암호를 쓰려면 7Z를 골라 주세요.")
    names = [p.name.lower() for p in srcs]
    if len(set(names)) != len(names):
        raise FtError("이름이 같은 파일이 있어 한 압축 파일에 넣을 수 없습니다.")
    first = srcs[0]
    base = first if len(srcs) == 1 else first.parent / (first.parent.name or "압축")
    if base.is_dir():
        base = base.with_name(base.name + ".x")  # 폴더 이름의 점이 확장자로 잘리지 않게 한다
    out = ctx.out(base, "", ext)
    if ext == "zip" and not password:
        entries = list(_walk(srcs))
        total = sum(p.stat().st_size for p, _ in entries if p.is_file()) or 1
        done = 0
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            for path, name in entries:
                name = unicodedata.normalize("NFC", name)  # 맥의 풀어쓴 한글 이름은 Windows에서 깨져 보인다
                if path.is_dir():
                    z.mkdir(name)
                    continue
                info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
                info.compress_type = zipfile.ZIP_DEFLATED
                with path.open("rb") as f, z.open(info, "w") as dst:
                    while block := f.read(CHUNK):
                        dst.write(block)
                        done += len(block)
                        ctx.progress(done / total, path.name)
    else:
        cmd = [find_tool("7z"), "a", f"-t{ext}", "-y", "-bsp1", "-bso0", "-sccUTF-8", "-xr!.filetool-*"]
        cmd += ["-mem=AES256", "-mcu=on"] if ext == "zip" else ["-mhe=on"] if password else []
        cmd += ["-p"] if password else []
        listing = ctx.scratch(first) / "list.txt"
        listing.write_text("\n".join(map(str, srcs)), encoding="utf-8")
        _run_7z(ctx, [*cmd, "-scsUTF-8", out, f"@{listing}"], password, twice=True)
    ctx.data["size"] = out.stat().st_size


def _run_7z(ctx: Context, cmd: list, password: str | None, *, twice: bool = False) -> str:
    if password and any(c in password for c in "\r\n"):
        raise FtError("암호에 줄바꿈을 넣을 수 없습니다.")

    def on_line(line: str) -> None:
        if m := re.search(r"(\d+)%", line):
            ctx.on_progress(int(m[1]) / 100, "")

    # 암호는 명령줄에 남지 않도록 표준 입력으로만 넘긴다.
    typed = f"{password or ''}\n" * (2 if twice else 1)
    done = run_tool(ctx, cmd, stdin=typed, on_line=on_line)
    if done.returncode > 1:
        text = done.stderr + done.stdout
        if "password" in text.lower():
            raise FtError("암호가 맞지 않습니다." if password else "암호가 걸린 압축 파일입니다. 암호를 넣어 주세요.")
        lines = [s for s in (done.stderr or done.stdout).splitlines() if s.strip()]
        raise FtError("압축 프로그램 오류: " + " ".join(lines[-3:]))
    return done.stdout


def _clean_name(name: str) -> Path | None:
    """압축 파일 안의 이름을 안전한 상대 경로로. '..'나 드라이브 이름으로 밖에 쓰는 것을 막는다."""
    parts = []
    for part in PurePosixPath(name.replace("\\", "/")).parts:
        part = re.sub(r'[<>:"|?*\x00-\x1f]', "_", unicodedata.normalize("NFC", part)).rstrip(". ")
        if part and part != "/":
            parts.append(f"_{part}" if _RESERVED.match(part) else part)
    if not parts or parts[0] == "__MACOSX":
        return None
    return Path(*parts)


_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)


def _zip_name(info: zipfile.ZipInfo) -> str:
    """예전 한국 압축 프로그램이 만든 ZIP은 이름이 CP949로 들어 있다."""
    if info.flag_bits & 0x800:
        return info.filename
    raw = info.filename.encode("cp437", errors="replace")
    for encoding in ("utf-8", "cp949"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def _check_space(folder: Path, size: int) -> None:
    if size > shutil.disk_usage(folder).free - 500_000_000:
        raise FtError("풀린 크기가 남은 디스크 공간보다 큽니다.")


@operation(
    "files", "extract", "압축 풀기", "ZIP·7Z·RAR·TAR 등을 풉니다. 예전 한글 ZIP의 깨진 파일 이름도 바로잡습니다.",
    formats.ARCHIVE, [Param("password", "password", "암호")], output="folder",
)
def extract(ctx: Context, src: Path, password: str | None) -> None:
    folder = ctx.out_folder(src, "풀림")
    try:
        if ext_of(src) == "zip" and zipfile.is_zipfile(src):
            with zipfile.ZipFile(src) as z:
                infos = z.infolist()
                if not any(i.flag_bits & 1 for i in infos):
                    return _unzip(ctx, z, infos, folder)
        elif tarfile.is_tarfile(src):
            with tarfile.open(src) as tar:
                members = tar.getmembers()
                _check_space(folder, sum(m.size for m in members))
                for i, member in enumerate(members):
                    ctx.progress(i / len(members), member.name)
                    if member.isfile() or member.isdir():
                        tar.extract(member, folder, filter="data")
            return None
    except (zipfile.BadZipFile, tarfile.TarError, EOFError) as e:
        raise FtError(f"압축 파일이 손상되었습니다: {e}") from None
    _extract_7z(ctx, src, folder, password)


def _unzip(ctx: Context, z: zipfile.ZipFile, infos: list[zipfile.ZipInfo], folder: Path) -> None:
    total = sum(i.file_size for i in infos) or 1
    _check_space(folder, total)
    done = 0
    for info in infos:
        name = _clean_name(_zip_name(info))
        if name is None:
            continue
        target = folder / name
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with z.open(info) as f, target.open("xb") as dst:
            while block := f.read(CHUNK):
                dst.write(block)
                done += len(block)
                ctx.progress(done / total, name.name)
        try:
            stamp = time.mktime((*info.date_time, 0, 0, -1))
            os.utime(target, (stamp, stamp))
        except (ValueError, OverflowError):
            pass  # 날짜가 비어 있는 ZIP


def _extract_7z(ctx: Context, src: Path, folder: Path, password: str | None) -> None:
    exe = find_tool("7z")
    listing = _run_7z(ctx, [exe, "l", "-slt", "-ba", "-sccUTF-8", src], password)
    sizes = [int(v) for v in re.findall(r"^Size = (\d+)", listing, re.M)]
    _check_space(folder, sum(sizes))
    for name in re.findall(r"^Path = (.+)$", listing, re.M):
        parts = PurePosixPath(name.replace("\\", "/")).parts
        if ".." in parts or name.startswith(("/", "\\")) or re.match(r"[a-zA-Z]:", name):
            raise FtError(f"폴더 밖에 쓰려는 압축 파일이라 풀지 않았습니다: {name}")
    _run_7z(ctx, [exe, "x", "-y", "-bsp1", "-bso0", "-sccUTF-8", f"-o{folder}", src], password)
    for path in list(folder.rglob("*")):
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            path.unlink()


def _renamed(path: Path, index: int, template: str, find: str, replace: str, regex: bool, start: int) -> str:
    stem = path.stem
    if find:
        try:
            stem = re.sub(find, replace, stem) if regex else stem.replace(find, replace)
        except re.error as e:
            raise FtError(f"정규식이 올바르지 않습니다: {e}") from None

    def token(m: re.Match) -> str:
        if m[1] == "name":
            return stem
        if m[1] == "date":
            return time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime))
        return str(start + index).zfill(int(m[2] or 0))

    name = re.sub(r"\{(name|date|n)(?::(\d{1,2}))?\}", token, template) + path.suffix
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or _RESERVED.match(name) or not Path(name).stem.strip(" ."):
        raise FtError(f"파일 이름으로 쓸 수 없습니다: {name}")
    return name


@operation(
    "files", "rename", "이름 한꺼번에 바꾸기",
    "규칙에 따라 파일 이름을 바꿉니다. 바뀔 이름을 미리 볼 수 있고, 되돌릴 수도 있습니다.", (),
    [
        Param(
            "template", "text", "이름 모양", "{name}: 원래 이름, {n:03}: 세 자리 번호, {date}: 수정한 날짜", default="{name}"
        ),
        Param("find", "text", "찾을 글자", default=""),
        Param("replace", "text", "바꿀 글자", default=""),
        Param("regex", "bool", "정규식으로 찾기", default=False),
        Param("start", "int", "시작 번호", default=1, min=0),
        Param("apply", "bool", "적용", "켜야 실제로 바뀝니다. 끄면 바뀔 이름만 보여 줍니다", default=False),
    ],
    mode="many", output="data", modifies_input=True,
)
def rename(ctx, srcs: list[Path], template, find, replace, regex, start, apply: bool) -> None:
    plan = [
        (src, src.with_name(_renamed(src, i, template, find or "", replace or "", regex, start)))
        for i, src in enumerate(srcs)
    ]
    targets = [str(t).lower() for _, t in plan]
    sources = {str(s).lower() for s in srcs}
    for (src, target), key in zip(plan, targets):
        if targets.count(key) > 1:
            raise FtError(f"여러 파일이 같은 이름이 됩니다: {target.name} (번호 {{n}}을 넣어 보세요)")
        if target.exists() and key not in sources:
            raise FtError(f"이미 있는 이름입니다: {target.name}")
    changes = [(s, t) for s, t in plan if s.name != t.name]
    ctx.data |= {"applied": False, "changes": [{"from": s.name, "to": t.name} for s, t in changes]}
    if not changes:
        ctx.message = "바뀌는 이름이 없습니다."
        return
    if not apply:
        ctx.message = f"{len(changes)}개가 바뀔 예정입니다. 아직 바꾸지 않았습니다."
        return
    _move_all(changes)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "renames.jsonl").open("a", encoding="utf-8") as f:
        for s, t in changes:
            f.write(json.dumps({"from": str(s), "to": str(t)}, ensure_ascii=False) + "\n")
    ctx.data["applied"] = True
    ctx.outputs = [t for _, t in plan]
    ctx.message = f"{len(changes)}개의 이름을 바꿨습니다."


def _move_all(changes: list[tuple[Path, Path]]) -> None:
    """이름을 서로 맞바꾸는 경우도 되도록 임시 이름을 거친다. 중간에 실패하면 모두 되돌린다."""
    done: list[tuple[Path, Path]] = []

    def move(a: Path, b: Path) -> None:
        rename_exclusive(a, b)
        done.append((a, b))

    middle = [(s, s.with_name(f".filetool-{uuid.uuid4().hex}"), t) for s, t in changes]
    try:
        for s, m, _ in middle:
            move(s, m)
        for _, m, t in middle:
            move(m, t)
    except OSError as e:
        for a, b in reversed(done):
            os.rename(b, a)
        raise FtError(f"이름을 바꾸지 못해 모두 원래대로 돌려놓았습니다: {e.strerror}") from None


@operation(
    "files", "undo-rename", "이름 되돌리기", "이 도구로 바꾼 파일 이름을 직전 이름으로 되돌립니다.", (),
    mode="many", output="data", modifies_input=True,
)
def undo_rename(ctx: Context, srcs: list[Path]) -> None:
    log = STATE / "renames.jsonl"
    records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    def key(path) -> str:
        return unicodedata.normalize("NFC", str(path)).lower()

    latest = {key(r["to"]): Path(r["from"]) for r in records}
    changes = []
    for src in srcs:
        old = latest.get(key(src))
        if old is None:
            raise FtError(f"이 도구로 이름을 바꾼 기록이 없습니다: {src.name}")
        if old.exists() and str(old).lower() not in {str(s).lower() for s in srcs}:
            raise FtError(f"원래 이름을 다른 파일이 쓰고 있습니다: {old.name}")
        changes.append((src, src.with_name(old.name)))
    _move_all(changes)
    ctx.outputs = [t for _, t in changes]
    ctx.data["changes"] = [{"from": s.name, "to": t.name} for s, t in changes]
    ctx.message = f"{len(changes)}개의 이름을 되돌렸습니다."


@operation(
    "files", "hash", "해시 확인", "파일이 온전한지 비교할 수 있는 해시 값을 구합니다.", (),
    [
        Param(
            "algorithm", "choice", "방식", default="sha256",
            choices={"sha256": "SHA-256", "sha512": "SHA-512", "sha1": "SHA-1", "md5": "MD5"},
        ),
        Param("expected", "text", "비교할 값", "적으면 같은지 알려 줍니다"),
    ],
    output="data",
)
def hash_file(ctx: Context, src: Path, algorithm: str, expected: str | None) -> None:
    digest, size, done = hashlib.new(algorithm), src.stat().st_size or 1, 0
    with src.open("rb") as f:
        while block := f.read(CHUNK * 4):
            digest.update(block)
            done += len(block)
            ctx.progress(done / size)
    ctx.data |= {"algorithm": algorithm, "hash": digest.hexdigest()}
    ctx.message = digest.hexdigest()
    if expected:
        match = expected.strip().lower() == digest.hexdigest()
        ctx.data["match"] = match
        ctx.message += " (일치합니다)" if match else " (비교한 값과 다릅니다)"


def _decode(raw: bytes, source: str) -> tuple[str, str]:
    boms = (("utf-8-sig", b"\xef\xbb\xbf"), ("utf-16", b"\xff\xfe"), ("utf-16", b"\xfe\xff"))
    if source != "auto":
        candidates = [source]
    elif found := [name for name, bom in boms if raw.startswith(bom)]:
        candidates = found
    else:
        if b"\0" in raw:
            raise FtError("글자로 된 파일이 아닙니다.")
        candidates = ["utf-8", "cp949"]
    for name in candidates:
        try:
            return raw.decode(name), name
        except UnicodeDecodeError:
            continue
    raise FtError("글자 인코딩을 알아낼 수 없습니다. 원본 인코딩을 직접 골라 주세요.")


@operation(
    "files", "encoding", "글자 깨짐 고치기", "텍스트·CSV·자막 파일의 인코딩을 바꿉니다 (EUC-KR ↔ UTF-8).",
    formats.TEXT,
    [
        Param(
            "to", "choice", "바꿀 인코딩", default="utf-8-sig",
            choices={"utf-8-sig": "UTF-8 (엑셀 호환)", "utf-8": "UTF-8", "cp949": "EUC-KR(CP949)"},
        ),
        Param(
            "source", "choice", "원본 인코딩", default="auto",
            choices={"auto": "자동", "cp949": "EUC-KR(CP949)", "utf-8": "UTF-8", "utf-16": "UTF-16"},
        ),
    ],
)
def encoding(ctx: Context, src: Path, to: str, source: str) -> None:
    text, found = _decode(src.read_bytes(), source)
    try:
        data = text.removeprefix("\ufeff").encode(to)
    except UnicodeEncodeError as e:
        raise FtError(f"EUC-KR로 나타낼 수 없는 글자가 있습니다: {text[e.start : e.end][:5]}") from None
    ctx.out(src, {"utf-8-sig": "utf8", "utf-8": "utf8", "cp949": "euckr"}[to], ext_of(src) or "txt").write_bytes(data)
    ctx.data |= {"from": found, "to": to}
