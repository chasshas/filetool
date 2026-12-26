import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from filetool.core.runner import expand_inputs


@pytest.fixture
def tree(tmp_path):
    folder = tmp_path / "자료 v1.2"
    (folder / "하위").mkdir(parents=True)
    (folder / "빈 폴더").mkdir()
    (folder / "메모.txt").write_text("안녕", encoding="utf-8")
    (folder / "하위" / "b.bin").write_bytes(bytes(range(256)) * 50)
    return folder


def contents(root: Path):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("fmt, password", [("zip", None), ("zip", "pass 1!"), ("7z", None), ("7z", "비밀 1!")])
def test_archive_round_trip(tree, tmp_path, go, fail, fmt, password):
    params = {"password": password} if password else {}
    archive = go("files.compress", tree, format=fmt, **params).outputs[0]
    assert archive.name == f"자료 v1.2.{fmt}"
    result = go("files.extract", archive, tmp_path / "푼 곳", **params)
    assert contents(tmp_path / "푼 곳" / "자료 v1.2") == contents(tree) and len(result.outputs) == 2
    if password:
        assert "넣어 주세요" in fail("files.extract", archive, tmp_path / "x1")
        assert "맞지 않" in fail("files.extract", archive, tmp_path / "x2", password="틀림")


def test_zip_password_must_be_ascii(tree, fail):
    assert "7Z" in fail("files.compress", tree, format="zip", password="비밀")


def test_compress_several_files(tree, tmp_path, go):
    files = [tree / "메모.txt", tree / "하위" / "b.bin"]
    with zipfile.ZipFile(go("files.compress", files, tmp_path / "모음.zip").outputs[0]) as z:
        assert z.namelist() == ["메모.txt", "b.bin"]


def test_old_korean_zip_names(tmp_path, go):
    src = tmp_path / "옛날.zip"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("PLACEHOLDER", "내용")
    raw = "한글이름.t".encode("cp949")
    assert len(raw) == 10
    data = src.read_bytes().replace(b"PLACEHOLDER", raw + b"x")
    src.write_bytes(data)
    assert go("files.extract", src).outputs[0].name == "한글이름.tx"


def test_archive_cannot_escape(tmp_path, go):
    src, out = tmp_path / "나쁜.zip", tmp_path / "안쪽" / "풀림"
    with zipfile.ZipFile(src, "w") as z:
        for name in ("../../탈출.txt", "C:/탈출2.txt", "/탈출3.txt", "con.txt"):
            z.writestr(name, "x")
    result = go("files.extract", src, out)
    assert len(result.outputs) == 4 and all(p.is_relative_to(out) for p in result.outputs)

    bad = tmp_path / "나쁜.tar"
    with tarfile.open(bad, "w") as t:
        info = tarfile.TarInfo("../탈출.txt")
        info.size = 1
        t.addfile(info, io.BytesIO(b"x"))
    from filetool.core.runner import run

    run("files.extract", [bad], output=tmp_path / "안쪽" / "tar")
    assert not list(tmp_path.glob("탈출*")) and not list((tmp_path / "안쪽").glob("탈출*"))


def test_damaged_archive(tmp_path, fail):
    bad = tmp_path / "깨짐.zip"
    bad.write_bytes(b"PK\x03\x04garbage")
    assert fail("files.extract", bad)


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_rename_preview_apply_undo(tmp_path, go):
    folder = tmp_path / "사진들"
    folder.mkdir()
    files = [folder / f"IMG_{i}.jpg" for i in (10, 11, 12)]
    [f.write_text(f.name) for f in files]
    rule = {"template": "여행_{n:03}", "start": 5}
    assert go("files.rename", files, **rule).data["changes"][0] == {"from": "IMG_10.jpg", "to": "여행_005.jpg"}
    assert names(folder) == ["IMG_10.jpg", "IMG_11.jpg", "IMG_12.jpg"]
    done = go("files.rename", files, apply=True, **rule)
    assert names(folder) == ["여행_005.jpg", "여행_006.jpg", "여행_007.jpg"]
    go("files.undo-rename", done.outputs)
    assert names(folder) == ["IMG_10.jpg", "IMG_11.jpg", "IMG_12.jpg"]


def test_rename_can_swap_and_refuses_collisions(tmp_path, go, fail):
    folder = tmp_path / "f"
    folder.mkdir()
    one, two = folder / "1.txt", folder / "2.txt"
    one.write_text("하나"), two.write_text("둘")
    go("files.rename", [two, one], template="{n}", apply=True)  # 2→1, 1→2
    assert (one.read_text(), two.read_text()) == ("둘", "하나")
    assert "같은 이름" in fail("files.rename", [one, two], template="같음", apply=True)
    assert "이미 있는" in fail("files.rename", [one], find="1", replace="2", apply=True)
    assert "쓸 수 없습니다" in fail("files.rename", [one], template="../{name}", apply=True)
    assert names(folder) == ["1.txt", "2.txt"]


def test_rename_regex(tmp_path, go):
    src = tmp_path / "보고서(1) 최종.txt"
    src.write_text("x")
    data = go("files.rename", src, find=r"\(\d+\)\s*", replace="_", regex=True).data
    assert data["changes"] == [{"from": src.name, "to": "보고서_최종.txt"}]


def test_hash(tmp_path, go):
    src = tmp_path / "a.txt"
    src.write_bytes(b"abc")
    result = go("files.hash", src, algorithm="md5", expected="900150983CD24FB0D6963F7D28E17F72")
    assert result.data["match"] is True
    assert go("files.hash", src, algorithm="md5", expected="0").data["match"] is False


@pytest.mark.parametrize("source", ["cp949", "utf-8", "utf-8-sig", "utf-16"])
def test_encoding(tmp_path, go, source):
    src = tmp_path / "명단.csv"
    src.write_bytes("이름,나이\r\n홍길동,30\r\n".encode(source))
    assert go("files.encoding", src).outputs[0].read_bytes() == "\ufeff이름,나이\r\n홍길동,30\r\n".encode()
    assert go("files.encoding", src, to="cp949").outputs[0].read_bytes() == "이름,나이\r\n홍길동,30\r\n".encode("cp949")


def test_encoding_refuses_loss_and_binary(tmp_path, fail):
    src = tmp_path / "a.txt"
    src.write_text("이모지 😀", encoding="utf-8")
    assert "나타낼 수 없는" in fail("files.encoding", src, to="cp949")
    src.write_bytes(b"\x00\x01\x02")
    assert "글자로 된 파일이" in fail("files.encoding", src)


def test_wildcards(tmp_path, monkeypatch):
    for n in (10, 2, 1):
        (tmp_path / f"p{n}.txt").write_text("")
    monkeypatch.chdir(tmp_path)
    assert expand_inputs(["p*.txt"]) == ["p1.txt", "p2.txt", "p10.txt"]
