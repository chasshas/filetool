"""오디오 기능 (FFmpeg)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from filetool.core import formats
from filetool.core.context import Context
from filetool.core.errors import FtError
from filetool.core.formats import ext_of
from filetool.core.media import AUDIO_CODECS, Media, audio_args, clip_range, ffmpeg, need_audio, seek_args
from filetool.core.registry import Param, operation

from .video import END, START

FORMATS = {"mp3": "MP3", "m4a": "M4A", "wav": "WAV", "flac": "FLAC", "ogg": "OGG", "opus": "Opus"}
BITRATE = Param("bitrate", "int", "음질(kbps)", "MP3·M4A·OGG·Opus에만 씁니다", default=192, min=32, max=320)


def _bitrate(media: Media) -> int:
    """다시 압축할 때 원본보다 나빠지지 않을 만큼."""
    source = int(media.audio.get("bit_rate") or media.raw.get("format", {}).get("bit_rate") or 192_000)
    return min(320, max(128, round(source / 1000)))


def _cover(media: Media, ext: str) -> list:
    if media.cover and ext in ("mp3", "m4a", "flac"):
        return ["-map", f"0:{media.cover['index']}", "-c:v", "copy", "-disposition:v", "attached_pic"]
    return []


def _ext(ctx: Context, src: Path) -> str:
    wanted = ctx.requested_ext
    return wanted if wanted in AUDIO_CODECS else ext_of(src)


@operation(
    "audio", "convert", "포맷 변환", "오디오 형식을 바꿉니다.", formats.AUDIO,
    [Param("format", "choice", "바꿀 형식", "비우면 저장할 이름의 확장자를 따릅니다", choices=FORMATS), BITRATE],
)
def convert(ctx: Context, src: Path, format: str | None, bitrate: int) -> None:
    ext = format or ctx.requested_ext
    if ext not in AUDIO_CODECS:
        raise FtError("바꿀 형식(format)을 정해 주세요.")
    media = need_audio(src)
    out = ctx.out(src, "변환" if ext == ext_of(src) else "", ext)
    args = ["-i", src, "-map", f"0:{media.audio['index']}", *_cover(media, ext), *audio_args(ext, bitrate, media.audio)]
    ffmpeg(ctx, [*args, out], duration=media.duration)


@operation("audio", "cut", "구간 자르기", "오디오에서 원하는 구간만 남깁니다.", formats.AUDIO, [START, END])
def cut(ctx: Context, src: Path, start, end) -> None:
    if start is None and end is None:
        raise FtError("시작이나 끝 시간을 정해 주세요.")
    media = need_audio(src)
    begin, length = clip_range(media, start, end)
    ext = _ext(ctx, src)
    args = [*seek_args(begin, length, src), "-map", f"0:{media.audio['index']}", *audio_args(ext, _bitrate(media), media.audio)]
    ffmpeg(ctx, [*args, ctx.out(src, "컷", ext)], duration=length)
    ctx.data |= {"start": begin, "duration": round(length, 3)}


@operation(
    "audio", "concat", "오디오 합치기", "여러 오디오를 순서대로 이어 붙입니다.", formats.AUDIO,
    [Param("format", "choice", "형식", "비우면 첫 파일과 같은 형식", choices=FORMATS)], mode="many", min_files=2,
)
def concat(ctx: Context, srcs: list[Path], format: str | None) -> None:
    medias = [need_audio(s) for s in srcs]
    ext = format or _ext(ctx, srcs[0])
    inputs, graph, labels = [], [], ""
    for i, (src, m) in enumerate(zip(srcs, medias)):
        inputs += ["-i", src]
        graph.append(f"[{i}:{m.audio['index']}]aresample=48000,aformat=channel_layouts=stereo[a{i}]")
        labels += f"[a{i}]"
    graph.append(f"{labels}concat=n={len(srcs)}:v=0:a=1[a]")
    args = [*inputs, "-filter_complex", ";".join(graph), "-map", "[a]", *audio_args(ext, max(map(_bitrate, medias)))]
    ffmpeg(ctx, [*args, ctx.out(srcs[0], "합본", ext)], duration=sum(m.duration for m in medias))


@operation(
    "audio", "normalize", "음량 맞추기", "크고 작은 음량을 기준에 맞춥니다. 영상을 넣으면 화면은 그대로 두고 소리만 바꿉니다.",
    formats.AUDIO + formats.VIDEO,
    [
        Param(
            "target", "choice", "기준", default="-16",
            choices={"-14": "유튜브·음악 (-14 LUFS)", "-16": "말소리·팟캐스트 (-16 LUFS)", "-23": "방송 (-23 LUFS)"},
        )
    ],
)
def normalize(ctx: Context, src: Path, target: str) -> None:
    media = need_audio(src)
    stream = f"0:{media.audio['index']}"
    goal = f"loudnorm=I={target}:TP=-1.5:LRA=11"
    report = ffmpeg(
        ctx, ["-i", src, "-map", stream, "-af", f"{goal}:print_format=json", "-f", "null", "-"],
        duration=media.duration, span=(0, 0.4), message="음량 재는 중",
    )
    found = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", report)
    if not found:
        raise FtError("음량을 재지 못했습니다.")
    m = json.loads(found[0])
    if m["input_i"] == "-inf":
        raise FtError("소리가 없는 파일이라 음량을 맞출 수 없습니다.")
    apply = (
        f"{goal}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
        f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true"
    )
    rate = ["-ar", media.audio.get("sample_rate") or 48000]
    if media.video:
        ext = ext_of(src)
        sound = "opus" if ext == "webm" else "m4a"
        streams = ["-map", f"0:{media.video['index']}", "-c:v", "copy", "-map", stream]
        faststart = ["-movflags", "+faststart"] if ext in ("mp4", "mov", "m4v") else []
        args = [*streams, "-af", apply, *rate, *audio_args(sound, 192, media.audio), *faststart]
    else:
        ext = _ext(ctx, src)
        args = ["-map", stream, *_cover(media, ext), "-af", apply, *rate, *audio_args(ext, _bitrate(media), media.audio)]
    out = ctx.out(src, "음량", ext)
    ffmpeg(ctx, ["-i", src, *args, out], duration=media.duration, span=(0.4, 1), message="음량 맞추는 중")
    ctx.data |= {"before_lufs": float(m["input_i"]), "target_lufs": float(target)}
    ctx.message = f"{m['input_i']} → {target} LUFS"
