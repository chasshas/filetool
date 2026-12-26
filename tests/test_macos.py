"""macOS에서 달라지는 동작."""

import sys
import unicodedata
import zipfile

import pytest

from filetool.core import process
from filetool.core.context import rename_exclusive

mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS 전용")


def test_rename_never_overwrites(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("new"), b.write_text("old")
    with pytest.raises(FileExistsError):
        rename_exclusive(a, b)
    assert a.read_text() == "new" and b.read_text() == "old"
    folder, empty = tmp_path / "폴더", tmp_path / "빈"
    folder.mkdir(), empty.mkdir()
    with pytest.raises(FileExistsError):
        rename_exclusive(folder, empty)
    assert folder.exists()
    rename_exclusive(a, tmp_path / "c")
    assert (tmp_path / "c").read_text() == "new" and not a.exists()


def test_zip_names_are_composed(tmp_path, go):
    src = tmp_path / unicodedata.normalize("NFD", "한글.txt")
    src.write_text("x")
    out = go("files.compress", src, tmp_path / "a.zip").outputs[0]
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == [unicodedata.normalize("NFC", "한글.txt")]


@mac
def test_tools_are_found_with_a_bare_path(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    process.find_tool.cache_clear()
    try:
        assert process.find_tool("ffmpeg").is_file() and process.find_tool("7z").is_file()
    finally:
        process.find_tool.cache_clear()


@mac
def test_korean_fonts():
    from filetool.ops.image import _text_stamp
    from filetool.ops.pdf import _font

    assert "Gothic" in _font().name
    # 글꼴에 한글이 없으면 서로 다른 글자가 똑같은 네모로 그려진다.
    assert _text_stamp("가", 100, (0, 0, 0)).tobytes() != _text_stamp("힣", 100, (0, 0, 0)).tobytes()


@mac
def test_hancom_fonts_are_passed_to_rhwp():
    from pathlib import Path

    from filetool.ops.hwp import _font_env

    if not Path("/Applications/Hancom Office HWP.app").exists():
        pytest.skip("한컴오피스가 없습니다")
    assert "Hancom Office HWP.app" in _font_env()["RHWP_FONT_PATH"]


@mac
def test_gpu_uses_videotoolbox(media, tmp_path, go):
    from filetool.core.media import probe

    for codec, name in (("h264", "h264"), ("h265", "hevc")):
        out = go("video.convert", media["video"], tmp_path / f"{codec}.mp4", codec=codec, gpu=True).outputs[0]
        assert probe(out).video["codec_name"] == name


@mac
def test_reveal_uses_open(tmp_path, monkeypatch):
    from filetool.gui import server

    calls = []
    monkeypatch.setattr(server.subprocess, "Popen", calls.append)
    app, src = server.App(), tmp_path / "a.txt"
    src.write_text("x")
    app.known.add(str(src))
    app.open({"path": str(src), "reveal": True})
    app.open({"path": str(src)})
    app.close()
    assert calls == [["/usr/bin/open", "-R", str(src)], ["/usr/bin/open", str(src)]]


def test_powerpoint_only_takes_files_without_macros(tmp_path):
    from filetool.core.errors import FtError
    from filetool.ops.office_mac import _check_no_macros

    def deck(name, *entries):
        with zipfile.ZipFile(tmp_path / name, "w") as z:
            for entry in ("ppt/presentation.xml", *entries):
                z.writestr(entry, "x")
        return tmp_path / name

    _check_no_macros(deck("ok.pptx"))
    old = tmp_path / "old.ppt"
    old.write_bytes(b"\xd0\xcf\x11\xe0")
    for bad in (old, deck("m.pptx", "ppt/vbaProject.bin"), deck("s.ppsx")):
        with pytest.raises(FtError, match="매크로"):
            _check_no_macros(bad)
