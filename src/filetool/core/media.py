"""ffprobe·ffmpeg 공통 처리."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from .context import Context
from .errors import FtError
from .process import find_tool, run_tool


@dataclass(frozen=True)
class Media:
    duration: float
    video: dict | None  # 앨범 표지는 영상으로 치지 않는다
    audio: dict | None
    cover: dict | None
    width: int = 0  # 회전 정보를 반영한, 실제로 보이는 크기
    height: int = 0
    fps: float = 0
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def hdr(self) -> bool:
        return bool(self.video) and self.video.get("color_transfer") in ("smpte2084", "arib-std-b67")


def probe(path: Path) -> Media:
    cmd = [find_tool("ffprobe"), "-v", "error", "-of", "json", "-show_format", "-show_streams", path]
    done = run_tool(None, cmd)
    if done.returncode:
        raise FtError(f"영상·오디오 파일로 읽을 수 없습니다: {path.name}")
    raw = json.loads(done.stdout)
    video = audio = cover = None
    for stream in raw.get("streams", []):
        kind = stream.get("codec_type")
        if kind == "video" and stream.get("disposition", {}).get("attached_pic"):
            cover = cover or stream
        elif kind == "video":
            video = video or stream
        elif kind == "audio":
            audio = audio or stream
    durations = [raw.get("format", {}).get("duration"), *(s.get("duration") for s in raw.get("streams", []))]
    duration = next((float(d) for d in durations if d not in (None, "N/A")), 0.0)
    width = height = 0
    fps = 0.0
    if video:
        width, height = video.get("width", 0), video.get("height", 0)
        turn = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s), 0)
        if round(turn) % 180:
            width, height = height, width
        num, _, den = (video.get("avg_frame_rate") or "0/1").partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0.0
        fps = fps if 1 <= fps <= 1000 else 30.0
    return Media(duration, video, audio, cover, width, height, fps, raw)


def need_video(path: Path) -> Media:
    media = probe(path)
    if not media.video:
        raise FtError(f"영상이 들어 있지 않은 파일입니다: {path.name}")
    return media


def need_audio(path: Path) -> Media:
    media = probe(path)
    if not media.audio:
        raise FtError(f"소리가 들어 있지 않은 파일입니다: {path.name}")
    return media


def ffmpeg(
    ctx: Context, args: list, *, duration: float = 0, span: tuple[float, float] = (0, 1), message: str = ""
) -> str:
    """ffmpeg를 실행하고 진행률을 span 구간에 맞춰 알린다. 오류 출력을 돌려준다."""

    def on_line(line: str) -> None:
        if duration and (m := re.match(r"out_time_us=(\d+)", line)):
            fraction = min(int(m[1]) / 1e6 / duration, 1)
            ctx.on_progress(span[0] + (span[1] - span[0]) * fraction, message)

    cmd = [find_tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    done = run_tool(ctx, cmd, on_line=on_line)
    if done.returncode:
        lines = [s.strip() for s in done.stderr.splitlines() if s.strip()]
        useful = [s for s in lines if re.search(r"error|invalid|not |could|fail|unsupported", s, re.I)]
        raise FtError("변환하지 못했습니다: " + " / ".join((useful or lines)[-3:]))
    return done.stderr


def clip_range(media: Media, start: float | None, end: float | None) -> tuple[float, float]:
    """(시작, 길이). 끝을 비우면 파일 끝까지."""
    begin = start or 0.0
    finish = min(end, media.duration) if end is not None and media.duration else (end or media.duration)
    if media.duration and begin >= media.duration:
        raise FtError(f"시작 시간이 전체 길이({media.duration:.1f}초)를 넘습니다.")
    if finish <= begin:
        raise FtError("끝 시간은 시작 시간보다 뒤여야 합니다.")
    return begin, finish - begin


def seek_args(begin: float, length: float, src: Path) -> list:
    return ["-ss", f"{begin:.3f}", "-t", f"{length:.3f}", "-i", src]


# 오디오 형식별 ffmpeg 옵션. 두 번째 값은 비트레이트를 정할 수 있는지.
AUDIO_CODECS = {
    "mp3": (["-c:a", "libmp3lame"], True),
    "m4a": (["-c:a", "aac"], True),
    "aac": (["-c:a", "aac"], True),
    "opus": (["-c:a", "libopus"], True),
    "ogg": (["-c:a", "libvorbis"], True),
    "wma": (["-c:a", "wmav2"], True),
    "wav": (["-c:a", "pcm_s16le"], False),
    "aiff": (["-c:a", "pcm_s16be"], False),
    "aif": (["-c:a", "pcm_s16be"], False),
    "flac": (["-c:a", "flac"], False),
}


@cache
def _has_encoder(name: str) -> bool:
    done = run_tool(None, [find_tool("ffmpeg"), "-v", "quiet", "-encoders"])
    return f" {name} " in done.stdout


def audio_args(ext: str, bitrate: int, source: dict | None = None) -> list:
    codec, lossy = AUDIO_CODECS[ext]
    if ext == "ogg" and not _has_encoder("libvorbis"):
        codec = ["-c:a", "libopus", "-ar", "48000"]  # Homebrew FFmpeg에는 libvorbis가 없다
    args = [*codec]
    if lossy:
        args += ["-b:a", f"{bitrate}k"]
    elif ext == "wav" and max(int((source or {}).get(k) or 0) for k in ("bits_per_raw_sample", "bits_per_sample")) > 16:
        args = ["-c:a", "pcm_s24le"]
    if ext == "opus":
        args += ["-ar", "48000"]
    elif ext in ("mp3", "m4a", "aac", "ogg", "wma") and "-ar" not in args and int((source or {}).get("sample_rate") or 0) > 48000:
        args += ["-ar", "48000"]
    return args


def info(path: Path) -> dict:
    media = probe(path)
    result: dict = {"duration": round(media.duration, 3)}
    if media.video:
        result |= {
            "width": media.width, "height": media.height, "fps": round(media.fps, 3),
            "video_codec": media.video.get("codec_name"), "hdr": media.hdr,
        }
    if media.audio:
        result |= {
            "audio_codec": media.audio.get("codec_name"),
            "sample_rate": int(media.audio.get("sample_rate") or 0),
            "channels": media.audio.get("channels"),
        }
    return result
