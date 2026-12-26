import io

import pytest
from PIL import Image, ImageChops

from filetool.ops.image import GPS_IFD, ORIENTATION


def same_pixels(a, b):
    a, b = (Image.open(p).convert("RGBA") for p in (a, b))
    return a.size == b.size and ImageChops.difference(a, b).getbbox(alpha_only=False) is None


def exif_with_gps(orientation=6):
    exif = Image.Exif()
    exif[ORIENTATION], exif[0x010F] = orientation, "Phone"
    exif.get_ifd(GPS_IFD).update({1: "N", 2: (37.0, 33.0, 0.0), 3: "E", 4: (126.0, 58.0, 0.0)})
    return exif


@pytest.mark.parametrize("ext", ["png", "webp", "avif", "heic", "gif", "bmp", "tiff", "ico", "jpg"])
def test_convert_to_everything(make_image, go, ext):
    out = go("image.convert", make_image("원본.png", mode="RGBA"), format=ext).outputs[0]
    with Image.open(out) as im:
        im.load()
        assert im.size == ((256, 256) if ext == "ico" else (400, 300))


@pytest.mark.parametrize("ext", ["heic", "avif", "webp"])
def test_convert_to_jpg(make_image, tmp_path, go, ext):
    out = go("image.convert", make_image(f"사진.{ext}"), output=tmp_path / "결과.jpg").outputs[0]
    with Image.open(out) as im:
        r, g, b = im.getpixel((50, 50))
        assert im.format == "JPEG" and r > 220 and g < 50


def test_transparent_becomes_white(tmp_path, go):
    src = tmp_path / "투명.png"
    Image.new("RGBA", (20, 20), (255, 0, 0, 0)).save(src)
    assert Image.open(go("image.convert", src, format="jpg").outputs[0]).getpixel((5, 5)) == (255, 255, 255)


def test_phone_photo_orientation(make_image, go):
    src = make_image("폰.jpg", exif=exif_with_gps())
    out = go("image.crop", src, rect="50%,0,50%,50%").outputs[0]  # 바로 선 상태에서 오른쪽 위
    with Image.open(out) as im:
        assert im.size == (150, 200) and im.getexif().get(ORIENTATION, 1) == 1
        assert im.getpixel((75, 100))[0] > 220 > 60 > im.getpixel((75, 100))[1]


def test_crop_ratio_and_errors(make_image, go, fail):
    src = make_image()
    assert Image.open(go("image.crop", src, ratio="1:1").outputs[0]).size == (300, 300)
    assert "벗어났" in fail("image.crop", src, rect="0,0,500,10")
    assert "정해 주세요" in fail("image.crop", src)


@pytest.mark.parametrize(
    "params, size",
    [
        ({"width": 200}, (200, 150)), ({"height": 600}, (800, 600)), ({"percent": 50}, (200, 150)),
        ({"width": 100, "height": 100}, (100, 75)), ({"width": 100, "height": 100, "fit": "cover"}, (100, 100)),
        ({"width": 100, "height": 100, "fit": "stretch"}, (100, 100)), ({"width": 900, "enlarge": False}, (400, 300)),
    ],
)
def test_resize(make_image, go, params, size):
    assert Image.open(go("image.resize", make_image(), **params).outputs[0]).size == size


def test_rotate(make_image, go):
    src = make_image("a.png")
    right = Image.open(go("image.rotate", src, action="90").outputs[0]).convert("RGB")
    assert right.size == (300, 400) and right.getpixel((290, 10)) == (255, 0, 0)
    flipped = Image.open(go("image.rotate", src, action="flip-h").outputs[0]).convert("RGB")
    assert flipped.getpixel((390, 10)) == (255, 0, 0)


def test_animation_survives(tmp_path, go):
    src = tmp_path / "움짤.gif"
    frames = [Image.new("RGB", (80, 60), c) for c in ("red", "green", "blue")]
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=[100, 200, 300], loop=0)
    for op, params in (("image.resize", {"width": 40}), ("image.convert", {"format": "webp"}), ("image.watermark", {"text": "가"})):
        with Image.open(go(op, src, **params).outputs[0]) as im:
            assert im.n_frames == 3, op
            im.seek(2)
            assert im.convert("RGB").getpixel((3, 3))[2] > 200


@pytest.mark.parametrize("name, fmt", [("a.jpg", None), ("a.png", None), ("a.png", "webp"), ("a.webp", None)])
def test_compress_hits_target(make_image, go, name, fmt):
    src = make_image(name, (900, 700))
    out = go("image.compress", src, target="40KB", **({"format": fmt} if fmt else {})).outputs[0]
    assert out.stat().st_size <= 40_000
    Image.open(out).load()


@pytest.mark.parametrize("name", ["a.jpg", "a.png", "a.webp"])
@pytest.mark.parametrize("what", ["all", "gps"])
def test_strip_is_lossless(make_image, go, name, what):
    src = make_image(name, exif=exif_with_gps())
    assert Image.open(src).getexif().get_ifd(GPS_IFD)
    out = go("image.strip", src, what=what).outputs[0]
    with Image.open(out) as im:
        exif = im.getexif()
        assert not exif.get_ifd(GPS_IFD) and exif[ORIENTATION] == 6
        assert exif.get(0x010F) == (None if what == "all" else "Phone")
    assert same_pixels(src, out)


def test_strip_progressive_jpeg_with_trailing_photo(make_image, go):
    """모션 포토처럼 뒤에 붙은 사진에도 위치가 들어 있다."""
    src = make_image("p.jpg", progressive=True, comment=b"secret-comment", exif=exif_with_gps())
    extra = io.BytesIO()
    Image.new("RGB", (8, 8)).save(extra, "JPEG", exif=exif_with_gps())
    src.write_bytes(src.read_bytes() + extra.getvalue())
    out = go("image.strip", src).outputs[0]
    data = out.read_bytes()
    assert b"secret" not in data and b"Phone" not in data and data.count(b"\xff\xd8\xff") == 1
    assert same_pixels(src, out)


@pytest.mark.parametrize("name", ["a.heic", "a.avif", "a.tiff"])
def test_strip_other_formats(make_image, go, name):
    src = make_image(name, exif=exif_with_gps(1), **({} if name == "a.tiff" else {"xmp": b"<x>exif:GPSLatitude</x>"}))
    for what, maker in (("all", None), ("gps", "Phone")):
        out = go("image.strip", src, what=what).outputs[0]
        exif = Image.open(out).getexif()
        assert not exif.get_ifd(GPS_IFD) and exif.get(0x010F) == maker
        assert b"GPSLatitude" not in out.read_bytes()


def test_watermark_position(make_image, go):
    src = make_image("a.png", (600, 400))
    out = go("image.watermark", src, text="홍길동", position="bottom-right", opacity=100, scale=30).outputs[0]
    box = ImageChops.difference(Image.open(src).convert("RGB"), Image.open(out).convert("RGB")).getbbox()
    assert box[0] > 380 and box[1] > 250 and box[2] <= 600
