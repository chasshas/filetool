"""영상 기능 (FFmpeg)."""

from __future__ import annotations

import sys
from pathlib import Path

from filetool.core import formats
from filetool.core.context import Context
from filetool.core.errors import FtError
from filetool.core.formats import ext_of
from filetool.core.media import Media, audio_args, clip_range, ffmpeg, need_audio, need_video, probe, seek_args
from filetool.core.registry import Param, operation
from filetool.core.values import centered_crop, format_size

START = Param("start", "time", "시작", "예: 1:30. 비우면 처음부터")
END = Param("end", "time", "끝", "비우면 끝까지")
RECT = Param("rect", "rect", "영역", "x,y,너비,높이. 픽셀이나 %. 예: 10%,10%,80%,80%")
RATIO = Param("ratio", "ratio", "비율", "영역을 비우면 가운데를 이 비율로 자릅니다. 예: 9:16")

# 아이폰 등의 HDR 영상을 그냥 8비트로 바꾸면 색이 뿌옇게 된다.
_TONEMAP = (
    "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
    "zscale=t=bt709:m=bt709:r=tv"
)
_EVEN = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
_COLOR = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
_KEEPABLE = ("mp4", "mov", "mkv", "m4v", "webm")
_CRF = {
    "h264": {"high": 18, "normal": 23, "small": 28},
    "h265": {"high": 20, "normal": 25, "small": 30},
    "av1": {"high": 24, "normal": 32, "small": 40},
    "vp9": {"high": 24, "normal": 31, "small": 38},
}
QUALITY = {"high": "높음", "normal": "보통", "small": "작은 용량"}


def _filters(media: Media, *extra: str) -> list:
    chain = [*([_TONEMAP] if media.hdr else []), *extra, _EVEN, "format=yuv420p"]
    return ["-vf", ",".join(chain), *(_COLOR if media.hdr else [])]


def _video_args(codec: str, quality: str, gpu: bool = False) -> list:
    crf = _CRF[codec][quality]
    if gpu:
        if codec not in ("h264", "h265"):
            raise FtError("그래픽카드 가속은 H.264와 H.265에서만 됩니다.")
        if sys.platform == "darwin":
            encoder = {"h264": "h264_videotoolbox", "h265": "hevc_videotoolbox"}[codec]
            args = ["-c:v", encoder, "-q:v", {"high": 65, "normal": 55, "small": 45}[quality]]
        else:
            encoder = {"h264": "h264_nvenc", "h265": "hevc_nvenc"}[codec]
            args = ["-c:v", encoder, "-preset", "p5", "-rc", "vbr", "-cq", crf + 1, "-b:v", 0]
    elif codec == "h264":
        args = ["-c:v", "libx264", "-preset", "medium", "-crf", crf]
    elif codec == "h265":
        args = ["-c:v", "libx265", "-preset", "medium", "-crf", crf, "-x265-params", "log-level=error"]
    elif codec == "av1":
        args = ["-c:v", "libsvtav1", "-preset", 7, "-crf", crf]
    else:
        args = ["-c:v", "libvpx-vp9", "-crf", crf, "-b:v", 0, "-row-mt", 1, "-cpu-used", 3]
    return [*args, "-tag:v", "hvc1"] if codec == "h265" else args


def _container(ext: str) -> list:
    return ["-movflags", "+faststart"] if ext in ("mp4", "mov", "m4v") else []


def _target_ext(ctx: Context, src: Path) -> str:
    if ctx.requested_ext in _KEEPABLE:
        return ctx.requested_ext
    return ext_of(src) if ext_of(src) in _KEEPABLE else "mp4"


def _streams(media: Media) -> list:
    return ["-map", f"0:{media.video['index']}", "-map", "0:a?"]


def _encode(ctx, src: Path, media: Media, ext: str, out: Path, filters: list, *, begin=None, length=None, **kw) -> None:
    webm = ext == "webm"
    source = seek_args(begin, length, src) if length is not None else ["-i", src]
    ffmpeg(
        ctx,
        [
            *source, *_streams(media), *filters, *_video_args("vp9" if webm else "h264", "high"),
            *audio_args("opus" if webm else "m4a", 160 if webm else 192, media.audio), *_container(ext), out,
        ],
        duration=length or media.duration, **kw,
    )


@operation(
    "video", "cut", "구간 자르기", "영상에서 원하는 구간만 남깁니다.", formats.VIDEO,
    [
        START, END,
        Param(
            "mode", "choice", "방식", default="accurate",
            choices={"accurate": "정확하게 (다시 압축)", "fast": "빠르게 (화질 그대로, 시작점이 조금 앞당겨질 수 있음)"},
        ),
    ],
)
def cut(ctx: Context, src: Path, start, end, mode: str) -> None:
    if start is None and end is None:
        raise FtError("시작이나 끝 시간을 정해 주세요.")
    media = need_video(src)
    begin, length = clip_range(media, start, end)
    if mode == "fast":
        ext = ext_of(src)
        out = ctx.out(src, "컷", ext)
        args = [*seek_args(begin, length, src), *_streams(media), "-c", "copy"]
        # MP4·MOV는 앞당겨진 부분을 재생에서 빼는 표시를 담을 수 있지만 다른 형식은 그렇지 않다.
        args += _container(ext) or ["-avoid_negative_ts", "make_zero"]
        ffmpeg(ctx, [*args, out], duration=length)
        length = probe(out).duration
    else:
        ext = _target_ext(ctx, src)
        out = ctx.out(src, "컷", ext)
        _encode(ctx, src, media, ext, out, _filters(media), begin=begin, length=length)
    ctx.data |= {"start": begin, "duration": round(length, 3)}


@operation(
    "video", "concat", "영상 합치기", "여러 영상을 순서대로 이어 붙입니다. 크기가 다르면 첫 영상에 맞춥니다.",
    formats.VIDEO, mode="many", min_files=2,
)
def concat(ctx: Context, srcs: list[Path]) -> None:
    medias = [need_video(s) for s in srcs]
    w, h = medias[0].width // 2 * 2, medias[0].height // 2 * 2
    fps = min(medias[0].fps, 60)
    ext = _target_ext(ctx, srcs[0])
    inputs, graph, labels = [], [], ""
    for i, (src, m) in enumerate(zip(srcs, medias)):
        inputs += ["-i", src]
        tone = f"{_TONEMAP}," if m.hdr else ""
        graph.append(
            f"[{i}:{m.video['index']}]{tone}scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.6f},format=yuv420p,setpts=PTS-STARTPTS[v{i}]"
        )
        # 소리와 화면 길이가 조금 달라도 뒤 영상이 밀리지 않게, 화면 길이에 소리를 맞춘다.
        length = float(m.video.get("duration") or m.duration)
        sound = (
            f"[{i}:{m.audio['index']}]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,apad"
            if m.audio else "anullsrc=r=48000:cl=stereo"
        )
        graph.append(f"{sound},atrim=duration={length:.6f}[a{i}]")
        labels += f"[v{i}][a{i}]"
    graph.append(f"{labels}concat=n={len(srcs)}:v=1:a=1[v][a]")
    webm = ext == "webm"
    ffmpeg(
        ctx,
        [
            *inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]",
            *_video_args("vp9" if webm else "h264", "high"), *audio_args("opus" if webm else "m4a", 192),
            *_container(ext), ctx.out(srcs[0], "합본", ext),
        ],
        duration=sum(m.duration for m in medias),
    )


_NATIVE_AUDIO = {
    "aac": "m4a", "alac": "m4a", "mp3": "mp3", "opus": "opus", "vorbis": "ogg", "flac": "flac", "pcm_s16le": "wav",
}


@operation(
    "video", "extract-audio", "소리 추출", "영상에서 소리만 뽑아 저장합니다.", formats.VIDEO,
    [
        Param(
            "format", "choice", "형식", default="mp3",
            choices={"mp3": "MP3", "m4a": "M4A", "wav": "WAV", "flac": "FLAC", "opus": "Opus", "copy": "원본 그대로"},
        ),
        Param("bitrate", "int", "음질(kbps)", "MP3·M4A·Opus에만 씁니다", default=192, min=32, max=320),
        START, END,
    ],
)
def extract_audio(ctx: Context, src: Path, format: str, bitrate: int, start, end) -> None:
    media = need_audio(src)
    begin, length = clip_range(media, start, end)
    if format == "copy":
        ext = _NATIVE_AUDIO.get(media.audio["codec_name"], "mka")
        codec = ["-c:a", "copy"]
    else:
        ext, codec = format, audio_args(format, bitrate, media.audio)
    args = [*seek_args(begin, length, src), "-map", f"0:{media.audio['index']}", "-vn", *codec]
    ffmpeg(ctx, [*args, ctx.out(src, "", ext)], duration=length)


@operation(
    "video", "convert", "포맷 변환", "영상 형식·코덱·크기를 바꿉니다.", formats.VIDEO,
    [
        Param(
            "format", "choice", "바꿀 형식", "비우면 저장할 이름의 확장자, 그것도 없으면 MP4",
            choices={"mp4": "MP4", "mov": "MOV", "mkv": "MKV", "webm": "WebM", "avi": "AVI"},
        ),
        Param(
            "codec", "choice", "압축 방식", default="auto",
            choices={
                "auto": "자동 (가장 잘 열리는 방식)", "h264": "H.264", "h265": "H.265", "av1": "AV1",
                "copy": "다시 압축하지 않음 (빠름)",
            },
        ),
        Param("quality", "choice", "화질", default="normal", choices=QUALITY),
        Param("height", "int", "세로 크기(px)", "예: 1080, 720. 비우면 그대로", min=64, max=4320),
        Param("fps", "int", "초당 프레임", "비우면 그대로", min=1, max=240),
        Param("gpu", "bool", "그래픽카드로 빠르게", ("Mac의 영상 가속기" if sys.platform == "darwin" else "NVIDIA 전용") + ". 같은 화질이면 용량이 조금 커집니다", default=False),
    ],
)
def convert(ctx: Context, src: Path, format, codec: str, quality: str, height, fps, gpu: bool) -> None:
    ext = format or (ctx.requested_ext if ctx.requested_ext in ("mp4", "mov", "mkv", "webm", "avi") else "mp4")
    media = need_video(src)
    out = ctx.out(src, "변환" if ext == ext_of(src) else "", ext)
    if codec == "copy":
        if height or fps:
            raise FtError("다시 압축하지 않으면 크기나 프레임을 바꿀 수 없습니다.")
        ffmpeg(ctx, ["-i", src, *_streams(media), "-c", "copy", *_container(ext), out], duration=media.duration)
        return
    if ext == "webm":
        if codec not in ("auto", "av1"):
            raise FtError("WebM은 H.264·H.265를 담을 수 없습니다. 압축 방식을 자동이나 AV1로 골라 주세요.")
        codec, sound = "vp9" if codec == "auto" else codec, audio_args("opus", 160)
    else:
        codec = "h264" if codec == "auto" else codec
        if ext == "avi" and codec != "h264":
            raise FtError("AVI에는 H.264만 쓸 수 있습니다.")
        sound = audio_args("mp3" if ext == "avi" else "m4a", 192, media.audio)
    extra = [f"scale=-2:{height // 2 * 2}:flags=lanczos"] if height else []
    extra += [f"fps={fps}"] if fps else []
    ffmpeg(
        ctx,
        ["-i", src, *_streams(media), *_filters(media, *extra), *_video_args(codec, quality, gpu), *sound, *_container(ext), out],
        duration=media.duration,
    )
    ctx.message = f"{format_size(src.stat().st_size)} → {format_size(out.stat().st_size)}"


@operation(
    "video", "compress", "용량 줄이기", "정한 용량 이하가 되도록 압축합니다. 화질이 너무 나빠지면 크기도 줄입니다.",
    formats.VIDEO, [Param("target", "size", "목표 용량", "예: 10MB, 25MB", required=True)],
)
def compress(ctx: Context, src: Path, target: int) -> None:
    media = need_video(src)
    before = src.stat().st_size
    if before <= target:
        raise FtError(f"이미 {format_size(before)}라서 줄일 필요가 없습니다.")
    if not media.duration:
        raise FtError("영상 길이를 알 수 없어 용량을 계산할 수 없습니다.")
    total = target * 8 / media.duration
    sound = 0
    if media.audio:
        sound = next((b for b in (128_000, 96_000, 64_000, 48_000) if b <= total * 0.15), 32_000)
    out, log = ctx.out(src, "압축", "mp4"), ctx.scratch(src) / "pass"
    rate = total * 0.96 - sound
    for attempt in range(4):
        if rate < 20_000:
            raise FtError(f"길이가 {media.duration:.0f}초인 영상을 {format_size(target)}까지 줄일 수는 없습니다.")
        height = _fitting_height(media, rate)
        scale = [f"scale=-2:{height}:flags=lanczos"] if height < media.height else []
        common = [
            "-i", src, "-map", f"0:{media.video['index']}", *_filters(media, *scale), "-c:v", "libx264",
            "-preset", "medium", "-b:v", int(rate), "-maxrate", int(rate * 1.5), "-bufsize", int(rate * 3),
            "-passlogfile", log,
        ]
        step = f"{attempt + 1}번째 시도, " if attempt else ""
        ffmpeg(
            ctx, [*common, "-pass", 1, "-an", "-f", "null", "-"],
            duration=media.duration, span=(0, 0.4), message=f"{step}영상 분석 중",
        )
        audio = ["-map", f"0:{media.audio['index']}", "-c:a", "aac", "-b:a", sound, "-ac", 2] if media.audio else []
        ffmpeg(
            ctx, [*common, "-pass", 2, *audio, "-movflags", "+faststart", out],
            duration=media.duration, span=(0.4, 1), message=f"{step}압축 중",
        )
        after = out.stat().st_size
        if after <= target:
            break
        rate *= target / after * 0.96
    else:
        raise FtError(f"{format_size(target)} 이하로 줄이지 못했습니다.")
    ctx.data |= {"before": before, "after": after, "height": height}
    ctx.message = f"{format_size(before)} → {format_size(after)}"
    if scale:
        ctx.message += f", 세로 {media.height} → {height}"


def _fitting_height(media: Media, rate: float) -> int:
    """이 비트레이트에서 화면이 뭉개지지 않을 만한 세로 크기."""
    fps, ratio = min(media.fps or 30, 60), media.width / media.height
    heights = [media.height // 2 * 2, *(h for h in (1440, 1080, 720, 540, 480, 360, 240, 144) if h < media.height)]
    return next((h for h in heights if rate / (h * h * ratio * fps) >= 0.045), heights[-1])


@operation("video", "crop", "화면 자르기", "화면의 일부만 남깁니다. 세로 영상 만들기에도 씁니다.", formats.VIDEO, [RECT, RATIO])
def crop(ctx: Context, src: Path, rect, ratio) -> None:
    if not rect and not ratio:
        raise FtError("영역(rect)이나 비율(ratio)을 정해 주세요.")
    media = need_video(src)
    if rect:
        x, y, w, h = rect.to_pixels(media.width, media.height, even=True)
    else:
        x, y, w, h = (v // 2 * 2 for v in centered_crop(media.width, media.height, ratio))
    ext = _target_ext(ctx, src)
    _encode(ctx, src, media, ext, ctx.out(src, "자름", ext), _filters(media, f"crop={w}:{h}:{x}:{y}"))
    ctx.data["size"] = [w, h]


@operation("video", "mute", "소리 없애기", "영상은 그대로 두고 소리만 지웁니다.", formats.VIDEO)
def mute(ctx: Context, src: Path) -> None:
    media = need_audio(src)
    if not media.video:
        raise FtError(f"영상이 들어 있지 않은 파일입니다: {src.name}")
    ext = ext_of(src)
    args = ["-i", src, "-map", f"0:{media.video['index']}", "-c", "copy", "-an", *_container(ext)]
    ffmpeg(ctx, [*args, ctx.out(src, "음소거", ext)], duration=media.duration)


@operation(
    "video", "gif", "GIF 만들기", "영상의 한 구간을 움직이는 GIF로 만듭니다.", formats.VIDEO,
    [
        START, END,
        Param("width", "int", "너비(px)", "원본보다 커지지는 않습니다", default=480, min=16, max=1920),
        Param("fps", "int", "초당 프레임", default=12, min=1, max=50),
    ],
)
def gif(ctx: Context, src: Path, start, end, width: int, fps: int) -> None:
    media = need_video(src)
    begin, length = clip_range(media, start, end)
    tone = f"{_TONEMAP}," if media.hdr else ""
    graph = (
        f"[0:{media.video['index']}]{tone}fps={fps},scale={min(width, media.width)}:-1:flags=lanczos,split[a][b];"
        "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle"
    )
    out = ctx.out(src, "", "gif")
    ffmpeg(ctx, [*seek_args(begin, length, src), "-filter_complex", graph, "-loop", 0, out], duration=length)
    ctx.message = format_size(out.stat().st_size)


def _still(media: Media) -> list:
    return ["-vf", f"{_TONEMAP},format=rgb24"] if media.hdr else []


_STILLS = Param("format", "choice", "형식", default="png", choices={"png": "PNG", "jpg": "JPG"})


@operation(
    "video", "snapshot", "장면 캡처", "정한 순간의 화면을 이미지로 저장합니다.", formats.VIDEO,
    [Param("at", "time", "시간", "예: 0:05", default=0.0), _STILLS],
)
def snapshot(ctx: Context, src: Path, at: float, format: str) -> None:
    media = need_video(src)
    if media.duration and at >= media.duration:
        raise FtError(f"영상 길이({media.duration:.1f}초)를 넘는 시간입니다.")
    ext = ctx.requested_ext if ctx.requested_ext in ("png", "jpg", "jpeg") else format
    out = ctx.out(src, f"{at:.2f}초".replace(".", "_"), ext)
    # 마지막 프레임 뒤의 짧은 틈을 고르면 그림이 안 나오므로 조금 앞에서 다시 찾는다.
    for moment in (at, max(0, at - 1 / (media.fps or 30)), max(0, at - 0.5)):
        ffmpeg(
            ctx,
            ["-ss", f"{moment:.3f}", "-i", src, "-map", f"0:{media.video['index']}", *_still(media),
             "-frames:v", 1, "-update", 1, "-q:v", 2, out],
        )
        if out.exists() and out.stat().st_size:
            return


@operation(
    "video", "frames", "여러 장면 뽑기", "일정한 간격으로 화면을 이미지로 저장합니다.", formats.VIDEO,
    [
        Param("every", "float", "간격(초)", "장수를 정하면 쓰지 않습니다", default=5, min=0.04, max=36000),
        Param("count", "int", "장수", "영상 전체에서 고르게 뽑습니다", min=1, max=2000),
        _STILLS,
    ],
    output="folder",
)
def frames(ctx: Context, src: Path, every: float, count, format: str) -> None:
    media = need_video(src)
    if count:
        every = media.duration / count
    if every <= 0 or media.duration / every > 5000:
        raise FtError("장면이 너무 많습니다. 간격을 늘려 주세요.")
    folder = ctx.out_folder(src, "장면")
    tone = f"{_TONEMAP}," if media.hdr else ""
    # start_time=0: 첫 장면부터, round=down: 간격마다 그 순간의 화면
    ffmpeg(
        ctx,
        ["-i", src, "-map", f"0:{media.video['index']}", "-vf", f"{tone}fps={1 / every:.8f}:start_time=0:round=up",
         *(["-frames:v", count] if count else []), "-q:v", 2, folder / f"장면_%04d.{format}"],
        duration=media.duration,
    )
    ctx.data["count"] = len(list(folder.iterdir()))


