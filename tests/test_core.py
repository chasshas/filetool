import threading

import pytest
from conftest import leftovers

from filetool.core import values
from filetool.core.errors import Cancelled, FtError
from filetool.core.registry import load_all
from filetool.core.runner import PathPolicy, run


@pytest.mark.parametrize(
    "text, seconds", [("90", 90), ("1:30", 90), ("01:02:03.5", 3723.5), ("1m30s", 90), ("2h", 7200), (1.5, 1.5)]
)
def test_time(text, seconds):
    assert values.parse_time(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "1:75", "-3", "1:2:3:4"])
def test_bad_time(text):
    with pytest.raises(FtError):
        values.parse_time(text)


def test_format_time():
    assert [values.format_time(v) for v in (5, 65.5, 3600)] == ["0:05", "1:05.5", "1:00:00"]


@pytest.mark.parametrize(
    "spec, pages",
    [("1-3,5", [0, 1, 2, 4]), ("4-", [3, 4]), ("-2", [0, 1]), ("3-1", [2, 1, 0]), ("last,1", [4, 0]), ("all", [0, 1, 2, 3, 4])],
)
def test_pages(spec, pages):
    assert values.parse_pages(spec, 5) == pages


@pytest.mark.parametrize("spec", ["6", "0", "1-9", "a", "1,,2", "-"])
def test_bad_pages(spec):
    with pytest.raises(FtError):
        values.parse_pages(spec, 5)


def test_size_and_rect():
    assert values.parse_size("1.5MB") == 1_500_000
    assert values.Rect.parse("10%,10%,80%,80%").to_pixels(1000, 500) == (100, 50, 800, 400)
    with pytest.raises(FtError):
        values.Rect.parse("0,0,2000,10").to_pixels(1000, 500)


def test_definitions_are_consistent():
    for op in load_all().operations.values():
        names = [p.name for p in op.params]
        assert len(names) == len(set(names)), op.id
        for p in op.params:
            assert p.kind != "choice" or (p.choices and (p.default is None or p.default in p.choices)), (op.id, p.name)


def test_results_never_replace_existing_files(make_image, go, fail):
    src = make_image("a.png")
    before = src.read_bytes()
    first = go("image.rotate", src).outputs[0]
    second = go("image.rotate", src).outputs[0]
    assert (first.name, second.name) == ("a_회전.png", "a_회전 (2).png")
    assert "이미 있는" in fail("image.rotate", src, output=first)
    assert "원본" in fail("image.rotate", src, output=src)
    assert run("image.rotate", [src], output=src, overwrite=True).items[0].error  # 덮어쓰기를 켜도 원본은 지킨다
    assert run("image.rotate", [src], output=first, overwrite=True).ok
    assert src.read_bytes() == before
    assert not leftovers(src.parent)


def test_batch_keeps_going_after_a_failure(make_image, tmp_path):
    good, bad = make_image("좋음.jpg"), tmp_path / "깨짐.jpg"
    bad.write_bytes(b"nope")
    report = run("image.convert", [bad, good], {"format": "png"}, output=tmp_path / "결과")
    assert [bool(i.error) for i in report.items] == [True, False]
    assert report.outputs == [tmp_path / "결과" / "좋음.png"]


def test_cancel_leaves_nothing(media, tmp_path):
    cancel = threading.Event()
    out = tmp_path / "x.webm"
    with pytest.raises(Cancelled):
        run("video.convert", [media["video"]], {}, output=out, cancel=cancel, on_progress=lambda f, m: cancel.set())
    assert not list(tmp_path.iterdir())


def test_policy_blocks_other_folders(make_pdf, make_image, tmp_path):
    allowed = tmp_path / "허용"
    allowed.mkdir()
    policy = PathPolicy([allowed])
    outside = make_pdf()
    inside = allowed / "안.pdf"
    inside.write_bytes(outside.read_bytes())
    logo = make_image("logo.png")
    for args in (
        {"inputs": [outside]},
        {"inputs": [allowed / ".." / outside.name]},
        {"inputs": [inside], "output": tmp_path / "밖.pdf"},
    ):
        with pytest.raises(FtError, match="허용하지 않은"):
            run("pdf.rotate", policy=policy, **args)
    with pytest.raises(FtError, match="허용하지 않은"):
        run("pdf.watermark", [inside], {"image": str(logo)}, policy=policy)
    assert run("pdf.rotate", [inside], policy=policy).ok


def test_unknown_and_invalid_options(make_pdf):
    src = make_pdf()
    with pytest.raises(FtError, match="없는 옵션"):
        run("pdf.rotate", [src], {"angel": "90"})
    with pytest.raises(FtError, match="다음 중 하나"):
        run("pdf.rotate", [src], {"angle": "45"})
    with pytest.raises(FtError, match="다루지 않는 형식"):
        run("image.rotate", [src])


def test_many_jobs_at_once(media, tmp_path):
    """외부 프로그램을 동시에 여러 개 띄워도 서로 영향을 주지 않는다."""
    results = []

    def work(i):
        results.append(run("video.snapshot", [media["video"]], {"at": i * 0.5}, output=tmp_path / f"{i}.png").ok)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [True] * 8
