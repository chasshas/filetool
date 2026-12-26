import json
import shutil
import subprocess
import sys
import threading
import time

import pymupdf
import pytest
from PIL import Image

from filetool.core.errors import Cancelled
from filetool.core.process import find_tool
from filetool.core.runner import run


@pytest.fixture(scope="session")
def report_doc(tmp_path_factory):
    folder = tmp_path_factory.mktemp("hwp")
    text = "홍길동 팀장이 12월 22일 회의를 주재하였다."
    spec = {
        "version": "1", "title": "회의 결과",
        "blocks": [
            {"type": "paragraph", "text": text},
            {"type": "table", "rows": [["항목", "금액"], ["장비", "1,200,000원"], ["운영", "300,000원"]]},
            *({"type": "paragraph", "text": f"{i}번째 줄. {text * 3}"} for i in range(1, 60)),
        ],
    }
    (folder / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    out = folder / "보고서.hwpx"
    subprocess.run([find_tool("rhwp"), "scaffold", folder / "spec.json", "-o", out], check=True, capture_output=True)
    return out


@pytest.fixture
def doc(report_doc, tmp_path):
    return shutil.copy(report_doc, tmp_path)


def test_hwp_to_pdf(doc, go):
    result = go("hwp.to-pdf", doc)
    with pymupdf.open(result.outputs[0]) as pdf:
        assert pdf.page_count == result.data["pages"] >= 3 and "홍길동" in pdf[0].get_text()
    with pymupdf.open(go("hwp.to-pdf", doc, pages="2", mode="fast").outputs[0]) as pdf:
        assert pdf.page_count == 1


def test_hwp_to_images(doc, go):
    outs = go("hwp.to-images", doc, pages="1-2", dpi=72).outputs
    assert [p.name for p in outs] == ["보고서_1.png", "보고서_2.png"] and Image.open(outs[0]).width > 400


def test_hwp_to_text_and_markdown(doc, go):
    assert "1,200,000원" in go("hwp.to-text", doc).outputs[0].read_text(encoding="utf-8")
    outs = go("hwp.to-markdown", doc).outputs
    assert [p.name for p in outs] == ["보고서.md"]
    text = outs[0].read_text(encoding="utf-8")
    assert "59번째 줄" in text and "| 장비 | 1,200,000원 |" in text


def test_hwp_formats(doc, tmp_path, go):
    hwp = go("hwp.to-hwp", doc).outputs[0]
    assert hwp.read_bytes()[:4] == b"\xd0\xcf\x11\xe0"
    back = go("hwp.to-hwpx", hwp, tmp_path / "다시.hwpx").outputs[0]
    assert "홍길동" in go("hwp.to-text", back).outputs[0].read_text(encoding="utf-8")


def test_hwp_search_replace(doc, go, fail):
    found = go("hwp.search", doc, query="장비").data
    assert found["count"] == 1 and found["matches"][0]["page"] == 1
    out = go("hwp.replace", doc, find="홍길동", replace="김철수").outputs[0]
    text = go("hwp.to-text", out).outputs[0].read_text(encoding="utf-8")
    assert "김철수" in text and "홍길동" not in text
    assert "없습니다" in fail("hwp.replace", doc, find="--없는말", replace="x")


def test_hwp_tables(doc, tmp_path, go, fail):
    result = go("hwp.tables-to-csv", doc)
    csv = result.outputs[0]
    assert csv.name == "보고서_표1.csv" and csv.read_text(encoding="utf-8-sig").splitlines()[1] == '장비,"1,200,000원"'
    edited = tmp_path / "엑셀.csv"
    edited.write_bytes('항목,금액\r\n모니터,"5원"\r\n키보드,"3원"\r\n'.encode("cp949"))
    out = go("hwp.csv-to-table", doc, csv=str(edited)).outputs[0]
    assert "모니터" in go("hwp.to-text", out).outputs[0].read_text(encoding="utf-8")
    edited.write_text("하나\n", encoding="utf-8")
    assert "맞지 않습니다" in fail("hwp.csv-to-table", doc, csv=str(edited))


def test_hwp_pages(doc, go, fail):
    text = go("hwp.to-text", go("hwp.extract-pages", doc, pages="2").outputs[0]).outputs[0].read_text(encoding="utf-8")
    assert "회의 결과" not in text and "번째 줄" in text
    assert "이어진" in fail("hwp.extract-pages", doc, pages="1,3")


@pytest.mark.parametrize("params", [{}, {"layout": "editable", "format": "hwp"}, {"pages": "2"}])
def test_hwp_from_pdf(doc, tmp_path, go, params):
    pdf = go("hwp.to-pdf", doc, mode="fast").outputs[0]
    out = go("hwp.from-pdf", pdf, str(tmp_path / "x") + "/", **params).outputs[0]
    text = go("hwp.to-text", out).outputs[0].read_text(encoding="utf-8")
    assert "번째" in text and ("회의" in text) == ("pages" not in params or "회의를" in text)


def test_hwp_missing_field(doc, fail):
    assert "없는 누름틀" in fail("hwp.fill", doc, values={"성명": "홍길동"})


def test_hwp_damaged(tmp_path, fail):
    bad = tmp_path / "깨짐.hwp"
    bad.write_text("nope")
    assert fail("hwp.to-pdf", bad)


def _office_ready():
    if sys.platform != "win32":
        return False
    import winreg

    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Word.Application"))
        return True
    except OSError:
        return False


office = pytest.mark.skipif(not _office_ready(), reason="Microsoft Office가 없습니다")
RTF = r"{\rtf1\ansi\ansicpg949 {\fonttbl{\f0\fcharset129 Malgun Gothic;}}\f0 Office \'b9\'ae\'bc\'ad\par}"


@office
@pytest.mark.xdist_group("office")
def test_office(tmp_path, go, fail):
    memo, sheet = tmp_path / "메모.rtf", tmp_path / "표.csv"
    memo.write_text(RTF)
    sheet.write_bytes("이름,점수\r\n홍길동,90\r\n".encode("cp949"))
    with pymupdf.open(go("office.to-pdf", memo).outputs[0]) as pdf:
        assert "Office 문서" in pdf[0].get_text()
    with pymupdf.open(go("office.to-pdf", sheet).outputs[0]) as pdf:
        assert "홍길동" in pdf[0].get_text()
    locked = tmp_path / "잠김.docx"
    locked.write_bytes(b"\xd0\xcf\x11\xe0" + bytes(600))
    assert "암호" in fail("office.to-pdf", locked)


@office
@pytest.mark.xdist_group("office")
def test_office_cancel_closes_word(tmp_path):
    from filetool.ops.office import _pids

    before, cancel = _pids("winword.exe"), threading.Event()
    memo = tmp_path / "긴 문서.rtf"
    memo.write_text(RTF.replace("\\par}", "\\par " + ("page \\page " * 3000) + "}"))
    threading.Timer(3, cancel.set).start()
    with pytest.raises(Cancelled):
        run("office.to-pdf", [memo], cancel=cancel)
    time.sleep(2.5)
    assert not _pids("winword.exe") - before
