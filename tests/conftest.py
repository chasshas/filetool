import subprocess
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from filetool.core.process import find_tool
from filetool.core.runner import run


@pytest.fixture(autouse=True)
def home(tmp_path_factory, monkeypatch):
    from filetool.ops import files

    folder = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("FILETOOL_HOME", str(folder))  # 내 설정 파일이 시험에 끼어들지 않게
    monkeypatch.setattr(files, "STATE", folder)


@pytest.fixture
def go():
    """기능 하나를 실행하고 첫 결과를 돌려준다. 실패하면 테스트도 실패한다."""

    def call(op, inputs, output=None, **params):
        inputs = inputs if isinstance(inputs, (list, tuple)) else [inputs]
        report = run(op, inputs, params, output=output)
        assert report.ok, [i.error for i in report.items]
        return report.items[0]

    return call


@pytest.fixture
def fail():
    """실패해야 하는 실행. 오류 문구를 돌려준다."""

    def call(op, inputs, output=None, **params):
        from filetool.core.errors import FtError

        inputs = inputs if isinstance(inputs, (list, tuple)) else [inputs]
        try:
            report = run(op, inputs, params, output=output)
        except FtError as e:
            return str(e)
        assert not report.ok
        assert not leftovers(Path(inputs[0]).parent)
        return report.items[0].error

    return call


def leftovers(folder: Path) -> list[Path]:
    return list(folder.glob(".filetool-*"))


@pytest.fixture
def make_pdf(tmp_path):
    def make(name="문서.pdf", pages=5, **save):
        path = tmp_path / name
        with pymupdf.open() as doc:
            for i in range(pages):
                doc.new_page(width=400, height=600).insert_text((50, 100), f"{path.stem}-P{i + 1}", fontname="korea")
            doc.save(path, **save)
        return path

    return make


@pytest.fixture
def make_image(tmp_path):
    def make(name="사진.jpg", size=(400, 300), mode="RGB", **save):
        path = tmp_path / name
        im = Image.effect_noise(size, 60).convert("RGB")
        im.paste((255, 0, 0), (0, 0, size[0] // 2, size[1] // 2))  # 왼쪽 위가 빨강
        if mode == "RGBA":
            im.putalpha(Image.linear_gradient("L").resize(size))
        im.save(path, **save)
        return path

    return make


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    """시험용 영상·오디오. 한 번만 만든다."""
    folder = tmp_path_factory.mktemp("media")

    def ff(name, *args):
        subprocess.run([find_tool("ffmpeg"), "-v", "error", "-y", *map(str, args), folder / name], check=True)
        return folder / name

    x264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    video = ff(
        "영상 1.mp4", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6", "-f", "lavfi", "-i", "sine=440:d=6",
        *x264, "-g", 60, "-c:a", "aac",
    )
    return {
        "video": video,
        "silent": ff("무음.mov", "-f", "lavfi", "-i", "testsrc=s=270x480:r=25:d=2", *x264),
        "rotated": ff("회전.mp4", "-display_rotation", 90, "-i", video, "-t", 2, "-c", "copy"),
        "tone": ff("작은 소리.mp3", "-f", "lavfi", "-i", "sine=300:d=4", "-af", "volume=0.05"),
        "wav24": ff("고음질.wav", "-f", "lavfi", "-i", "sine=600:d=2", "-c:a", "pcm_s24le"),
    }
