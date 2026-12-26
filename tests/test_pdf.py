import pymupdf
import pytest
from PIL import Image

from filetool.core.runner import run


def labels(path):
    with pymupdf.open(path) as doc:
        return [page.get_text().split()[0] for page in doc]


def dark_box(page):
    """쪽을 그렸을 때 보이는 내용의 범위."""
    pix = page.get_pixmap(alpha=False, colorspace=pymupdf.csGRAY)
    im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    return im.point(lambda v: 255 if v < 250 else 0).getbbox()


def test_merge(make_pdf, go):
    a, b = make_pdf("가.pdf", 2), make_pdf("나.pdf", 1)
    result = go("pdf.merge", [b, a])
    assert labels(result.outputs[0]) == ["나-P1", "가-P1", "가-P2"]
    with pymupdf.open(result.outputs[0]) as doc:
        assert doc.get_toc() == [[1, "나", 1], [1, "가", 2]]


def test_split(make_pdf, go):
    src = make_pdf()
    assert len(go("pdf.split", src).outputs) == 5
    outs = go("pdf.split", src, ranges="1-2,5,4-3").outputs
    assert sorted(labels(p) for p in outs) == [["문서-P1", "문서-P2"], ["문서-P4", "문서-P3"], ["문서-P5"]]


def test_organize_delete_rotate(make_pdf, go, fail):
    src = make_pdf()
    out = go("pdf.organize", src, pages="3,1", rotate="3:90").outputs[0]
    assert labels(out) == ["문서-P3", "문서-P1"]
    with pymupdf.open(out) as doc:
        assert [p.rotation for p in doc] == [90, 0]
    assert labels(go("pdf.delete", src, pages="2-4").outputs[0]) == ["문서-P1", "문서-P5"]
    assert "모든 쪽" in fail("pdf.delete", src, pages="all")
    with pymupdf.open(go("pdf.rotate", src, angle="270", pages="2").outputs[0]) as doc:
        assert [p.rotation for p in doc] == [0, 270, 0, 0, 0]


def test_compress(tmp_path, make_image, go):
    src = go("pdf.from-images", make_image("큰.jpg", (3000, 2000), quality=98), output=tmp_path / "큰.pdf").outputs[0]
    out = go("pdf.compress", src, level="strong").outputs[0]
    assert out.stat().st_size < src.stat().st_size / 2
    again = go("pdf.compress", out, level="light")
    assert again.outputs[0].stat().st_size <= out.stat().st_size


def test_images_round_trip(make_pdf, make_image, tmp_path, go):
    outs = go("pdf.to-images", make_pdf(), pages="2-3", dpi=72, format="jpg").outputs
    assert [p.name for p in outs] == ["문서_2.jpg", "문서_3.jpg"]
    assert Image.open(outs[0]).size == (400, 600)

    exif = Image.Exif()
    exif[0x0112] = 6  # 휴대폰을 세워 찍은 사진
    tall = make_image("세로.jpg", (400, 300), exif=exif)
    heic = make_image("아이폰.heic", (300, 200))
    out = go("pdf.from-images", [tall, heic], output=tmp_path / "묶음.pdf", size="image").outputs[0]
    with pymupdf.open(out) as doc:
        assert [(round(p.rect.width), round(p.rect.height)) for p in doc] == [(300, 400), (225, 150)]
        pix = doc[0].get_pixmap()
        assert pix.pixel(pix.width - 20, 20)[0] > 200 and pix.pixel(pix.width - 20, 20)[1] < 60  # 빨강이 오른쪽 위로


def test_text(make_pdf, tmp_path, go, fail):
    assert "문서-P2" in go("pdf.to-text", make_pdf(), pages="2").outputs[0].read_text(encoding="utf-8")
    blank = tmp_path / "빈.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(blank)
    assert "OCR" in fail("pdf.to-text", blank)


def test_passwords(make_pdf, go, fail):
    src = make_pdf()
    locked = go("pdf.encrypt", src, password="비밀1", allow_copy=False).outputs[0]
    with pymupdf.open(locked) as doc:
        assert doc.needs_pass and doc.authenticate("비밀1") == 2
        assert not doc.permissions & pymupdf.PDF_PERM_COPY and doc.permissions & pymupdf.PDF_PERM_PRINT
    assert "암호가 걸린" in fail("pdf.rotate", locked)
    assert "맞지 않" in fail("pdf.decrypt", locked, password="틀림")
    with pymupdf.open(go("pdf.decrypt", locked, password="비밀1").outputs[0]) as doc:
        assert not doc.needs_pass and doc.page_count == 5
    assert "걸려 있지 않은" in fail("pdf.decrypt", src, password="x")


def test_owner_restrictions_need_the_owner_password(make_pdf, fail):
    src = make_pdf("제한.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="주인", user_pw="", permissions=0)
    assert "맞지 않" in fail("pdf.decrypt", src, password="아무거나")


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("crop", [False, True])
def test_marks_are_upright_and_placed(tmp_path, make_image, go, rotation, crop):
    src = tmp_path / "빈.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=600)
        if crop:
            page.set_cropbox(pymupdf.Rect(50, 80, 350, 580))
        page.set_rotation(rotation)
        doc.save(src)
    with pymupdf.open(go("pdf.watermark", src, text="대외비", angle=0, scale=50, opacity=100).outputs[0]) as doc:
        page = doc[0]
        x0, y0, x1, y1 = dark_box(page)
        w, h = page.rect.width, page.rect.height
        assert (x0 + x1) / 2 == pytest.approx(w / 2, abs=6) and (y0 + y1) / 2 == pytest.approx(h / 2, abs=12)
        assert x1 - x0 == pytest.approx(w / 2, rel=0.12) and x1 - x0 > (y1 - y0) * 2  # 가로로 읽힌다
    with pymupdf.open(go("pdf.page-numbers", src, format="{n}/{total}", position="bottom-right").outputs[0]) as doc:
        page = doc[0]
        x0, y0, x1, y1 = dark_box(page)
        assert page.rect.width - 50 < x1 < page.rect.width - 30 and page.rect.height - 40 < y0 < y1 < page.rect.height - 15
        assert page.get_text().strip() == "1/1"
    logo = make_image("logo.png", (200, 100))
    with pymupdf.open(go("pdf.watermark", src, image=str(logo), scale=50, opacity=100).outputs[0]) as doc:
        page = doc[0]
        w, h = page.rect.width, page.rect.height
        assert dark_box(page) == pytest.approx((w / 4, h / 2 - w / 8, w * 3 / 4, h / 2 + w / 8), abs=2)
        pix = page.get_pixmap()
        assert pix.pixel(round(w / 4) + 10, round(h / 2 - w / 8) + 10)[1] < 60  # 로고의 왼쪽 위가 빨강


def test_watermark_tilts_upward(tmp_path, go):
    """45도는 왼쪽 아래에서 오른쪽 위로 올라가는 방향이다."""
    src = tmp_path / "빈.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=400, height=400)
        doc.save(src)
    with pymupdf.open(go("pdf.watermark", src, text="ABCDEFGH", angle=45, opacity=100).outputs[0]) as doc:
        pix = doc[0].get_pixmap(colorspace=pymupdf.csGRAY)
        im = Image.frombytes("L", (pix.width, pix.height), pix.samples).point(lambda v: 255 if v < 250 else 0)
        assert im.crop((200, 0, 400, 200)).getbbox() and not im.crop((0, 0, 140, 140)).getbbox()


def test_image_watermark(make_pdf, make_image, go, fail):
    src, logo = make_pdf(pages=2), make_image("logo.png", (200, 100), "RGBA")
    out = go("pdf.watermark", src, image=str(logo), pages="1").outputs[0]
    with pymupdf.open(out) as doc:
        assert [len(p.get_images()) for p in doc] == [1, 0]
    assert "하나만" in fail("pdf.watermark", src)


def test_font_is_subset(make_pdf, go):
    out = go("pdf.watermark", make_pdf(), text="대외비").outputs[0]
    assert out.stat().st_size < 200_000


def test_damaged(tmp_path):
    bad = tmp_path / "깨짐.pdf"
    bad.write_bytes(b"not a pdf")
    assert "열 수 없습니다" in run("pdf.rotate", [bad]).items[0].error
