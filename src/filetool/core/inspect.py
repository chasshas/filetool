"""파일 정보와 미리보기."""

from __future__ import annotations

import tempfile
from pathlib import Path

from . import formats, media
from .context import Context, OutputSpec
from .errors import FtError
from .formats import kind_of
from .process import find_tool, run_tool


def file_info(path: Path) -> dict:
    from filetool.ops import hwp, image, pdf

    kind = kind_of(path)
    result = {"path": str(path), "name": path.name, "kind": kind, "size": path.stat().st_size}
    reader = {"pdf": pdf.info, "hwp": hwp.info, "image": image.info, "video": media.info, "audio": media.info}.get(kind)
    if reader:
        result |= reader(path)
    return result


def preview(path: Path, *, page: int = 1, at: float = 0.0, max_side: int = 1000) -> bytes:
    """PDF·한글은 쪽, 영상은 순간, 이미지는 전체를 PNG로 보여 준다."""
    from filetool.ops import hwp, image, pdf

    match kind_of(path):
        case "pdf":
            return pdf.render_page(path, page - 1, max_side)
        case "hwp":
            return hwp.render_page(path, page - 1, max_side)
        case "image":
            return image.render(path, max_side)
        case "video":
            return _frame(path, at, max_side)
        case "audio":
            return waveform(path)
    raise FtError(f"미리볼 수 없는 형식입니다: {path.name}")


def _frame(path: Path, at: float, max_side: int) -> bytes:
    info = media.need_video(path)
    with tempfile.TemporaryDirectory(prefix="filetool-") as tmp:
        out = Path(tmp) / "frame.png"
        limit = f"scale='min({max_side},iw)':'min({max_side},ih)':force_original_aspect_ratio=decrease"
        last = max(0.0, info.duration - 1.5 / (info.fps or 30))
        args = ["-ss", f"{min(at, last):.3f}", "-i", path, "-map", f"0:{info.video['index']}", "-vf", limit]
        media.ffmpeg(Context(OutputSpec(), []), [*args, "-frames:v", 1, "-update", 1, out])
        if not out.exists():
            raise FtError("이 순간의 화면을 읽을 수 없습니다.")
        return out.read_bytes()


def waveform(path: Path, width: int = 1200, height: int = 120) -> bytes:
    info = media.need_audio(path)
    with tempfile.TemporaryDirectory(prefix="filetool-") as tmp:
        out = Path(tmp) / "wave.png"
        graph = (
            f"[0:{info.audio['index']}]aformat=channel_layouts=mono,compand=attacks=0:points=-80/-80|-30/-15|0/-3,"
            f"showwavespic=s={width}x{height}:colors=#4f7cff"
        )
        media.ffmpeg(Context(OutputSpec(), []), ["-i", path, "-filter_complex", graph, "-frames:v", 1, out])
        return out.read_bytes()


def read_text(path: Path, password: str | None = None) -> list[str]:
    """쪽마다 나눈 본문 글자."""
    from filetool.ops import files, hwp, pdf

    kind = kind_of(path)
    if kind == "hwp":
        return hwp.read_text(path, password)
    if kind == "pdf":
        with pdf.LOCK, pdf.open_pdf(path) as doc:
            return [page.get_text(sort=True).rstrip() for page in doc]
    if kind in ("other", "office") and path.stat().st_size <= 20_000_000 and formats.ext_of(path) not in formats.OFFICE[:3]:
        return [files._decode(path.read_bytes(), "auto")[0].removeprefix("\ufeff")]
    raise FtError(f"글자를 읽을 수 없는 형식입니다: {path.name}")


def engine_status() -> dict[str, str]:
    """필요한 외부 프로그램이 준비됐는지."""
    result = {}
    for name, flag in (("ffmpeg", "-version"), ("ffprobe", "-version"), ("rhwp", "--version"), ("7z", "i")):
        try:
            path = find_tool(name)
            first = next((s for s in run_tool(None, [path, flag]).stdout.splitlines() if s.strip()), "")
            result[name] = f"{first[:70]}  ({path})"
        except FtError as e:
            result[name] = f"없음: {e}"
    return result
