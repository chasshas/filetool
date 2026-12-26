"""이미지 기능 (Pillow)."""

from __future__ import annotations

import io
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pillow_heif
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from filetool.core import formats
from filetool.core.context import Context
from filetool.core.errors import FtError
from filetool.core.formats import ext_of
from filetool.core.registry import Param, operation
from filetool.core.values import centered_crop, format_size

pillow_heif.register_heif_opener()

ORIENTATION, GPS_IFD = 0x0112, 0x8825
_FORMATS = {
    "jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF", "heic": "HEIF", "heif": "HEIF",
    "gif": "GIF", "bmp": "BMP", "tif": "TIFF", "tiff": "TIFF", "ico": "ICO",
}
# 원본 파일의 저장 구조를 적은 태그. 새 파일에 따라가면 안 된다.
_LAYOUT_TAGS = {254, 255, 256, 257, 258, 259, 262, 273, 277, 278, 279, 284, 317, 320, 322, 323, 324, 325, 338, 339, 513, 514}
# TIFF에 넣어도 안전한 설명용 태그: 설명, 제조사, 기종, 프로그램, 날짜, 작가, 저작권
_TIFF_TAGS = {270, 271, 272, 305, 306, 315, 33432}
_ANIMATED = {"GIF", "WEBP", "PNG", "AVIF"}
_LOSSY = {"JPEG", "WEBP", "AVIF", "HEIF"}
FORMAT_CHOICES = {
    "jpg": "JPG", "png": "PNG", "webp": "WebP", "avif": "AVIF", "heic": "HEIC", "gif": "GIF", "bmp": "BMP",
    "tiff": "TIFF", "ico": "ICO (아이콘)",
}
QUALITY = Param("quality", "int", "품질", "JPG·WebP·AVIF·HEIC에만 씁니다", default=90, min=1, max=100)


@dataclass
class Picture:
    frames: list[Image.Image]
    durations: list[int]
    loop: int
    exif: Image.Exif
    icc: bytes | None

    @property
    def size(self) -> tuple[int, int]:
        return self.frames[0].size

    def map(self, func: Callable[[Image.Image], Image.Image], ctx: Context | None = None) -> Picture:
        frames = []
        for i, frame in enumerate(self.frames):
            if ctx:
                ctx.progress(i / len(self.frames) * 0.8)
            frames.append(func(frame))
        return Picture(frames, self.durations, self.loop, self.exif, self.icc)


def open_image(path: Path) -> Image.Image:
    try:
        return Image.open(path)
    except UnidentifiedImageError:
        raise FtError(f"이미지를 열 수 없습니다. 파일이 손상되었거나 이미지가 아닙니다: {path.name}") from None
    except Image.DecompressionBombError:
        raise FtError(f"이미지가 너무 큽니다: {path.name}") from None


def load(path: Path, *, first_only: bool = False) -> Picture:
    """사진의 방향 정보를 실제 픽셀에 반영해서 읽는다. 움직이는 이미지는 모든 장면을 읽는다."""
    with open_image(path) as im:
        exif, icc = im.getexif(), im.info.get("icc_profile")
        animated = getattr(im, "is_animated", False) and im.format in _ANIMATED and not first_only
        frames, durations = [], []
        try:
            for i in range(im.n_frames if animated else 1):
                if animated:
                    im.seek(i)
                im.load()
                durations.append(int(im.info.get("duration", 100) or 100))
                frames.append(ImageOps.exif_transpose(im) if not animated else _plain(im))
        except (OSError, SyntaxError) as e:
            raise FtError(f"이미지가 손상되어 읽을 수 없습니다: {path.name} ({e})") from None
        for tag in (ORIENTATION, *_LAYOUT_TAGS):
            exif.pop(tag, None)
        for frame in frames:
            # 저장할 때 원본의 부가 정보가 몰래 따라가지 않게 한다. 남길 것은 encode가 따로 넣는다.
            for key in ("exif", "xmp", "XML:com.adobe.xmp", "photoshop", "comment", "metadata", "thumbnails"):
                frame.info.pop(key, None)
        return Picture(frames, durations, im.info.get("loop", 0), exif, icc)


def _plain(im: Image.Image) -> Image.Image:
    """팔레트 이미지를 RGB(A)로. 크기 조절과 합성이 제대로 되려면 필요하다."""
    if im.mode in ("RGB", "RGBA", "L", "LA", "I;16", "I", "F", "CMYK"):
        return im.copy()
    if im.mode == "1":
        return im.convert("L")
    return im.convert("RGBA" if "transparency" in im.info or im.mode in ("PA", "La", "RGBa") else "RGB")


def _flatten(im: Image.Image, background: tuple[int, int, int] = (255, 255, 255)) -> Image.Image:
    im = _plain(im)
    if im.mode in ("RGBA", "LA"):
        rgba = im.convert("RGBA")
        base = Image.new("RGB", im.size, background)
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    if im.mode in ("I;16", "I", "F"):
        return im.point(lambda v: v / 256).convert("L") if im.mode == "I;16" else im.convert("L")
    return im if im.mode in ("RGB", "L", "CMYK") else im.convert("RGB")


def encode(pic: Picture, target, ext: str, *, quality: int = 90, keep_metadata: bool = True) -> None:
    fmt = _FORMATS[ext]
    options: dict = {}
    frames = pic.frames if fmt in _ANIMATED else pic.frames[:1]
    if fmt in ("JPEG", "BMP"):
        frames = [_flatten(f) for f in frames]
    elif fmt in ("WEBP", "AVIF", "HEIF"):
        frames = [_plain(f) if f.mode not in ("I;16", "I", "F", "CMYK") else _flatten(f) for f in frames]
        frames = [f.convert("RGB") if f.mode in ("CMYK", "L") else f.convert("RGBA") if f.mode == "LA" else f for f in frames]
    elif fmt == "PNG":
        frames = [f.convert("RGB") if f.mode == "CMYK" else f for f in frames]
    # CMYK 프로필은 RGB로 바꾼 그림에 맞지 않는다.
    same_space = (pic.frames[0].mode == "CMYK") == (frames[0].mode == "CMYK")
    if keep_metadata and fmt not in ("BMP", "GIF", "ICO"):
        if pic.icc and same_space:
            options["icc_profile"] = pic.icc
        exif = pic.exif
        if fmt == "TIFF":
            exif = Image.Exif()
            exif.update({tag: value for tag, value in pic.exif.items() if tag in _TIFF_TAGS})
        if len(exif):
            options["exif"] = exif.tobytes()
    if fmt == "JPEG":
        options |= {"quality": quality, "optimize": True, "progressive": True}
        if quality >= 90:
            options["subsampling"] = 0
    elif fmt in _LOSSY:
        options["quality"] = quality
    elif fmt == "PNG":
        options["optimize"] = len(frames) == 1
    elif fmt == "TIFF":
        options["compression"] = "tiff_lzw"
    elif fmt == "ICO":
        icon = ImageOps.pad(frames[0].convert("RGBA"), (256, 256), color=(0, 0, 0, 0))
        icon.save(target, format="ICO", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
        return
    if len(frames) > 1:
        options |= {"save_all": True, "append_images": frames[1:], "duration": pic.durations, "loop": pic.loop}
        if fmt == "GIF":
            options["disposal"] = 2
    try:
        frames[0].save(target, format=fmt, **options)
    except (OSError, ValueError) as e:
        raise FtError(f"{ext.upper()}로 저장하지 못했습니다: {e}") from None


def _save(ctx: Context, src: Path, pic: Picture, suffix: str, quality: int = 92, ext: str | None = None) -> Path:
    wanted = ctx.requested_ext
    ext = ext or (wanted if wanted in _FORMATS else None) or ext_of(src)
    out = ctx.out(src, suffix, ext)
    ctx.progress(0.85, "저장하는 중")
    encode(pic, out, ext, quality=quality)
    ctx.data["size"] = list(pic.size)
    return out


@operation(
    "image", "convert", "포맷 변환", "이미지 형식을 바꿉니다. 아이폰 사진(HEIC)도 됩니다.", formats.IMAGE,
    [Param("format", "choice", "바꿀 형식", "비우면 저장할 이름의 확장자를 따릅니다", choices=FORMAT_CHOICES), QUALITY],
)
def convert(ctx: Context, src: Path, format: str | None, quality: int) -> None:
    ext = format or ctx.requested_ext
    if ext not in _FORMATS:
        raise FtError("바꿀 형식(format)을 정해 주세요.")
    pic = load(src)
    if len(pic.frames) > 1 and _FORMATS[ext] not in _ANIMATED:
        ctx.message = "움직이는 이미지라서 첫 장면만 저장했습니다."
    _save(ctx, src, pic, "", quality, ext)


@operation(
    "image", "crop", "자르기", "이미지의 일부만 남깁니다.", formats.IMAGE,
    [
        Param("rect", "rect", "영역", "x,y,너비,높이. 픽셀이나 %. 예: 10%,10%,80%,80%"),
        Param("ratio", "ratio", "비율", "영역을 비우면 가운데를 이 비율로 자릅니다. 예: 1:1"),
    ],
)
def crop(ctx: Context, src: Path, rect, ratio) -> None:
    if not rect and not ratio:
        raise FtError("영역(rect)이나 비율(ratio)을 정해 주세요.")
    pic = load(src)
    x, y, w, h = rect.to_pixels(*pic.size) if rect else centered_crop(*pic.size, ratio)
    _save(ctx, src, pic.map(lambda f: f.crop((x, y, x + w, y + h)), ctx), "자름")


@operation(
    "image", "resize", "크기 조절", "너비·높이나 비율로 크기를 바꿉니다.", formats.IMAGE,
    [
        Param("width", "int", "너비(px)", "하나만 적으면 비율을 지킵니다", min=1, max=30000),
        Param("height", "int", "높이(px)", min=1, max=30000),
        Param("percent", "float", "배율(%)", min=1, max=1000),
        Param(
            "fit", "choice", "맞춤 방식", "너비와 높이를 모두 적었을 때", default="contain",
            choices={"contain": "비율 유지, 안에 맞춤", "cover": "비율 유지, 넘치는 부분 자름", "stretch": "늘려서 맞춤"},
        ),
        Param("enlarge", "bool", "원본보다 크게도 허용", default=True),
    ],
)
def resize(ctx: Context, src: Path, width, height, percent, fit: str, enlarge: bool) -> None:
    if not (width or height or percent):
        raise FtError("너비, 높이, 배율 중 하나를 정해 주세요.")
    if percent and (width or height):
        raise FtError("배율은 너비·높이와 함께 쓸 수 없습니다.")
    pic = load(src)
    w, h = pic.size
    cover = False
    if percent:
        size = (w * percent / 100, h * percent / 100)
    elif width and height and fit != "contain":
        size, cover = (width, height), fit == "cover"
    else:
        scale = min((width or 10**9) / w, (height or 10**9) / h)
        size = (w * scale, h * scale)
    size = tuple(max(1, round(v)) for v in size)
    if not enlarge and (size[0] > w or size[1] > h):
        size, cover = (w, h), False
        ctx.message = "원본이 더 작아서 크기를 그대로 두었습니다."
    if size[0] * size[1] > 400_000_000:
        raise FtError("결과 이미지가 너무 큽니다.")

    def apply(frame: Image.Image) -> Image.Image:
        frame = _plain(frame)
        if cover:
            return ImageOps.fit(frame, size, Image.Resampling.LANCZOS)
        return frame.resize(size, Image.Resampling.LANCZOS)

    _save(ctx, src, pic.map(apply, ctx), "크기조절")


@operation(
    "image", "rotate", "회전·반전", "돌리거나 뒤집습니다.", formats.IMAGE,
    [
        Param(
            "action", "choice", "동작", default="90",
            choices={"90": "오른쪽 90°", "180": "180°", "270": "왼쪽 90°", "flip-h": "좌우 반전", "flip-v": "상하 반전"},
        )
    ],
)
def rotate(ctx: Context, src: Path, action: str) -> None:
    how = {
        "90": Image.Transpose.ROTATE_270, "180": Image.Transpose.ROTATE_180, "270": Image.Transpose.ROTATE_90,
        "flip-h": Image.Transpose.FLIP_LEFT_RIGHT, "flip-v": Image.Transpose.FLIP_TOP_BOTTOM,
    }[action]
    _save(ctx, src, load(src).map(lambda f: f.transpose(how), ctx), "회전")


@operation(
    "image", "compress", "용량 줄이기", "정한 용량 이하가 되도록 품질을, 그래도 크면 크기를 줄입니다.", formats.IMAGE,
    [
        Param("target", "size", "목표 용량", "예: 500KB, 2MB", required=True),
        Param(
            "format", "choice", "저장 형식", "비우면 원본 형식. PNG는 WebP나 JPG로 바꾸면 화질이 더 좋습니다",
            choices={"jpg": "JPG", "webp": "WebP", "avif": "AVIF", "png": "PNG"},
        ),
    ],
)
def compress(ctx: Context, src: Path, target: int, format: str | None) -> None:
    before = src.stat().st_size
    ext = format or (ctx.requested_ext if ctx.requested_ext in _FORMATS else ext_of(src))
    pic = load(src)
    data, scale, note = None, 1.0, ""
    if before <= target and _FORMATS[ext] == _FORMATS[ext_of(src)]:
        data = src.read_bytes()
        note = "이미 목표보다 작아서 그대로 저장했습니다."
    attempt = 0
    while data is None:
        ctx.progress(min(0.1 + attempt * 0.1, 0.9), "알맞은 화질을 찾는 중")
        size = tuple(max(1, round(v * scale)) for v in pic.size)
        scaled = pic if scale == 1 else pic.map(lambda f: _plain(f).resize(size, Image.Resampling.LANCZOS))
        data, smallest = _best_under(ctx, scaled, ext, target)
        if data is None:
            if min(size) <= 16:
                raise FtError(f"{format_size(target)} 이하로는 줄일 수 없습니다.")
            scale *= min(0.9, max(0.3, (target / smallest) ** 0.5))
        attempt += 1
    ctx.out(src, "압축", ext).write_bytes(data)
    note = note or f"{format_size(before)} → {format_size(len(data))}"
    if scale < 1:
        note += f", 크기 {pic.size[0]}×{pic.size[1]} → {size[0]}×{size[1]}"
    ctx.message = note
    ctx.data |= {"before": before, "after": len(data)}


def _best_under(ctx: Context, pic: Picture, ext: str, target: int) -> tuple[bytes | None, int]:
    """목표 용량 안에서 가장 좋은 화질. 못 맞추면 (None, 가장 작았던 크기)."""

    def attempt(picture: Picture, quality: int) -> bytes:
        ctx.check()
        buffer = io.BytesIO()
        encode(picture, buffer, ext, quality=quality)
        return buffer.getvalue()

    fmt = _FORMATS[ext]
    if fmt not in _LOSSY:
        data = attempt(pic, 90)
        if len(data) > target and fmt == "PNG" and len(pic.frames) == 1:
            method = Image.Quantize.FASTOCTREE
            data = attempt(pic.map(lambda f: f.convert("RGBA").quantize(256, method=method)), 90)
        return (data if len(data) <= target else None), len(data)
    low, high, best = 30, 95, None
    smallest = attempt(pic, low)
    if len(smallest) > target:
        return None, len(smallest)
    best = smallest
    while high - low > 2:
        middle = (low + high + 1) // 2
        data = attempt(pic, middle)
        if len(data) <= target:
            low, best = middle, data
        else:
            high = middle - 1
    return best, len(best)


@operation(
    "image", "strip", "위치·촬영정보 제거", "사진에 숨어 있는 GPS 위치나 촬영 정보를 지웁니다. JPG·PNG·WebP는 화질이 그대로입니다.",
    formats.IMAGE,
    [
        Param(
            "what", "choice", "지울 정보", default="all",
            choices={"all": "전부 (위치, 기기, 날짜, 편집 기록)", "gps": "위치만"},
        )
    ],
)
def strip(ctx: Context, src: Path, what: str) -> None:
    raw = src.read_bytes()
    with open_image(src) as im:
        fmt, exif = im.format, im.getexif()
    kept = Image.Exif()
    if what == "gps":
        kept.load(exif.tobytes())
        kept.get_ifd(GPS_IFD).clear()
        if GPS_IFD in kept:
            del kept[GPS_IFD]
    elif ORIENTATION in exif:
        kept[ORIENTATION] = exif[ORIENTATION]  # 지우면 사진이 누워 보인다
    exif_bytes = kept.tobytes() if len(kept) else b""
    if fmt in ("JPEG", "MPO"):
        data = _strip_jpeg(raw, exif_bytes)
    elif fmt == "PNG":
        data = _strip_png(raw, exif_bytes)
    elif fmt == "WEBP":
        data = _strip_webp(raw, exif_bytes)
    else:
        pic = load(src)
        for tag in (ORIENTATION, *_LAYOUT_TAGS):
            kept.pop(tag, None)
        pic.exif = kept
        buffer = io.BytesIO()
        encode(pic, buffer, ext_of(src), quality=95)
        data = buffer.getvalue()
    ctx.out(src, "정보제거", ext_of(src)).write_bytes(data)
    ctx.message = "위치 정보를 지웠습니다." if what == "gps" else "숨은 정보를 지웠습니다."


def _strip_jpeg(raw: bytes, exif: bytes) -> bytes:
    """그림 데이터는 건드리지 않고 부가 정보 구간만 뺀다."""
    out = bytearray(b"\xff\xd8")
    if exif:
        payload = exif if exif.startswith(b"Exif\0\0") else b"Exif\0\0" + exif
        out += b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    pos = 2
    while pos < len(raw) - 1:
        if raw[pos] != 0xFF:
            raise FtError("JPG 구조가 올바르지 않습니다.")
        marker = raw[pos + 1]
        if marker == 0xFF:  # 채움 바이트
            pos += 1
            continue
        if marker == 0xD9:
            break
        length = struct.unpack_from(">H", raw, pos + 2)[0]
        segment = raw[pos : pos + 2 + length]
        pos += 2 + length
        body = segment[4:]
        keep = (
            not (0xE0 <= marker <= 0xEF or marker == 0xFE)  # 그림을 푸는 데 필요한 구간
            or (marker == 0xE0 and body.startswith(b"JFIF\0"))
            or (marker == 0xE2 and body.startswith(b"ICC_PROFILE\0"))
            or (marker == 0xEE and body.startswith(b"Adobe"))
        )
        if keep:
            out += segment
        if marker == 0xDA:  # 압축된 그림 데이터는 다음 표식까지 그대로 옮긴다
            start = pos
            while True:
                pos = raw.find(b"\xff", pos)
                if pos < 0 or pos + 1 >= len(raw):
                    pos = len(raw)
                    break
                if raw[pos + 1] == 0 or 0xD0 <= raw[pos + 1] <= 0xD7:
                    pos += 2
                    continue
                break
            out += raw[start:pos]
    # EOI 뒤에 붙은 데이터(모션 포토, 보조 사진)에도 위치가 들어 있을 수 있어 버린다.
    return bytes(out + b"\xff\xd9")


def _strip_png(raw: bytes, exif: bytes) -> bytes:
    import zlib

    out, pos = bytearray(raw[:8]), 8
    while pos + 8 <= len(raw):
        length, name = struct.unpack_from(">I4s", raw, pos)
        chunk = raw[pos : pos + 12 + length]
        pos += 12 + length
        if name not in (b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"):
            out += chunk
        if name == b"IHDR" and exif:
            body = exif.removeprefix(b"Exif\0\0")
            out += struct.pack(">I", len(body)) + b"eXIf" + body + struct.pack(">I", zlib.crc32(b"eXIf" + body))
        if name == b"IEND":
            break
    return bytes(out)


def _strip_webp(raw: bytes, exif: bytes) -> bytes:
    chunks, pos = [], 12
    while pos + 8 <= len(raw):
        name, length = struct.unpack_from("<4sI", raw, pos)
        body = raw[pos + 8 : pos + 8 + length]
        pos += 8 + length + (length & 1)
        if name not in (b"EXIF", b"XMP "):
            chunks.append((name, body))
    if chunks and chunks[0][0] == b"VP8X":
        flags = chunks[0][1][0] & ~0x0C
        if exif:
            flags |= 0x08
            chunks.append((b"EXIF", exif.removeprefix(b"Exif\0\0")))
        chunks[0] = (b"VP8X", bytes([flags]) + chunks[0][1][1:])
    payload = b"WEBP"
    for name, body in chunks:
        payload += name + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


_CORNERS = {
    "center": "가운데", "bottom-right": "오른쪽 아래", "bottom-left": "왼쪽 아래", "top-right": "오른쪽 위",
    "top-left": "왼쪽 위", "tile": "전체에 반복",
}


@operation(
    "image", "watermark", "워터마크", "글자나 로고를 이미지 위에 넣습니다.", formats.IMAGE,
    [
        Param("text", "text", "글자", "글자나 이미지 중 하나를 정합니다"),
        Param("image", "path", "로고 파일"),
        Param("position", "choice", "위치", default="bottom-right", choices=_CORNERS),
        Param("opacity", "int", "진하기(%)", default=50, min=1, max=100),
        Param("scale", "int", "크기(이미지 너비의 %)", default=25, min=1, max=100),
        Param("color", "color", "글자 색", default=(255, 255, 255)),
    ],
)
def watermark(ctx, src: Path, text, image, position: str, opacity: int, scale: int, color) -> None:
    if bool(text) == bool(image):
        raise FtError("글자와 이미지 중 하나만 정해 주세요.")
    pic = load(src)
    w, h = pic.size
    width = max(1, round(w * scale / 100))
    if text:
        stamp = _text_stamp(text, width, color)
    else:
        with open_image(image) as logo:
            stamp = ImageOps.exif_transpose(logo).convert("RGBA")
        stamp = stamp.resize((width, max(1, round(stamp.height * width / stamp.width))), Image.Resampling.LANCZOS)
    stamp.putalpha(stamp.getchannel("A").point(lambda a: a * opacity // 100))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gap = round(min(w, h) * 0.03)
    if position == "tile":
        step_x, step_y = stamp.width + max(gap * 3, 8), stamp.height + max(gap * 4, 8)
        for row, y in enumerate(range(gap, h, step_y)):
            for x in range(gap - (step_x // 2 if row % 2 else 0), w, step_x):
                layer.paste(stamp, (x, y))
    else:
        x = {"left": gap, "right": w - stamp.width - gap}.get(position.split("-")[-1], (w - stamp.width) // 2)
        y = {"top": gap, "bottom": h - stamp.height - gap}.get(position.split("-")[0], (h - stamp.height) // 2)
        layer.paste(stamp, (x, y))

    def apply(frame: Image.Image) -> Image.Image:
        had_alpha = "A" in frame.mode or "transparency" in frame.info
        merged = Image.alpha_composite(frame.convert("RGBA"), layer)
        return merged if had_alpha else merged.convert("RGB")

    _save(ctx, src, pic.map(apply, ctx), "워터마크")


def _text_stamp(text: str, width: int, color: tuple[int, int, int]) -> Image.Image:
    def font(size: float):
        # ttc 안의 6번이 굵은 글씨다.
        for name, index in (("malgunbd.ttf", 0), ("malgun.ttf", 0), ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 6)):
            try:
                return ImageFont.truetype(name, size, index=index)
            except OSError:
                continue
        return ImageFont.load_default(size)

    base = ImageDraw.Draw(Image.new("L", (1, 1))).multiline_textbbox((0, 0), text, font=font(100))
    size = max(6, 100 * width / max(1, base[2] - base[0]))
    face, edge = font(size), max(1, round(size / 24))
    box = ImageDraw.Draw(Image.new("L", (1, 1))).multiline_textbbox((0, 0), text, font=face, stroke_width=edge)
    stamp = Image.new("RGBA", (max(1, round(box[2] - box[0])), max(1, round(box[3] - box[1]))), (*color, 0))
    # 밝은 곳과 어두운 곳 어디서나 읽히도록 반대 밝기의 얇은 테두리를 두른다.
    outline = (0, 0, 0, 110) if sum(color) > 380 else (255, 255, 255, 110)
    ImageDraw.Draw(stamp).multiline_text(
        (-box[0], -box[1]), text, font=face, fill=(*color, 255), stroke_width=edge, stroke_fill=outline
    )
    return stamp


def watermark_png(path: Path, opacity: int) -> tuple[bytes, float]:
    """PDF 워터마크용: 투명도를 입힌 PNG와 높이/너비 비율."""
    with open_image(path) as im:
        stamp = ImageOps.exif_transpose(im).convert("RGBA")
    stamp.thumbnail((2000, 2000))
    stamp.putalpha(stamp.getchannel("A").point(lambda a: a * opacity // 100))
    buffer = io.BytesIO()
    stamp.save(buffer, "PNG")
    return buffer.getvalue(), stamp.height / stamp.width


def pdf_ready(path: Path):
    """PDF에 넣을 이미지 데이터를 (바이트, 너비, 높이, dpi)로 내놓는다. JPG·PNG는 화질 손실 없이 그대로 쓴다."""
    with open_image(path) as im:
        dpi = float(im.info.get("dpi", (96, 96))[0] or 96)
        dpi = dpi if 30 <= dpi <= 2400 else 96
        count = getattr(im, "n_frames", 1) if im.format == "TIFF" else 1
        if im.format in ("JPEG", "PNG") and im.getexif().get(ORIENTATION, 1) == 1:
            yield path.read_bytes(), im.width, im.height, dpi
            return
        for i in range(count):
            im.seek(i)
            frame = ImageOps.exif_transpose(im)
            buffer = io.BytesIO()
            if im.format in ("JPEG", "MPO", "HEIF", "AVIF") or (im.format == "WEBP" and frame.mode == "RGB"):
                _flatten(frame).save(buffer, "JPEG", quality=95, subsampling=0)
            else:
                _plain(frame).save(buffer, "PNG")
            yield buffer.getvalue(), frame.width, frame.height, dpi


def render(path: Path, max_side: int) -> bytes:
    pic = load(path, first_only=True)
    frame = _plain(pic.frames[0])
    frame = frame if frame.mode in ("RGB", "RGBA", "L", "LA") else _flatten(frame).convert("RGB")
    frame.thumbnail((max_side, max_side))
    buffer = io.BytesIO()
    frame.save(buffer, "PNG")
    return buffer.getvalue()


def info(path: Path) -> dict:
    with open_image(path) as im:
        exif = im.getexif()
        width, height = im.size
        if exif.get(ORIENTATION, 1) >= 5:
            width, height = height, width
        return {
            "width": width,
            "height": height,
            "format": im.format,
            "frames": getattr(im, "n_frames", 1),
            "has_gps": bool(exif.get_ifd(GPS_IFD)),
        }
