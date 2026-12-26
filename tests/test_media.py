import subprocess

import pytest
from PIL import Image

from filetool.core.media import probe
from filetool.core.process import find_tool


def loudness(path):
    cmd = [find_tool("ffmpeg"), "-hide_banner", "-i", path, "-af", "ebur128", "-f", "null", "-"]
    text = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8").stderr
    return float(text.rpartition("I:")[2].split()[0])


def test_cut_accurate(media, tmp_path, go):
    m = probe(go("video.cut", media["video"], tmp_path / "a.mp4", start="0:01.5", end="4").outputs[0])
    assert m.duration == pytest.approx(2.5, abs=0.08) and m.audio and (m.width, m.height) == (640, 360)


def test_cut_starts_at_the_right_picture(media, tmp_path, go):
    clip = go("video.cut", media["video"], tmp_path / "a.mp4", start=2.5, end=4).outputs[0]
    first = go("video.snapshot", clip, tmp_path / "1.png", at=0).outputs[0]
    wanted = go("video.snapshot", media["video"], tmp_path / "2.png", at=2.5).outputs[0]
    a, b = (Image.open(p).convert("L").resize((64, 36)) for p in (first, wanted))
    assert max(abs(x - y) for x, y in zip(a.tobytes(), b.tobytes())) < 40


def test_cut_fast_keeps_quality(media, tmp_path, go):
    result = go("video.cut", media["video"], tmp_path / "a.mp4", start=2, end=5, mode="fast")
    assert probe(result.outputs[0]).video["codec_name"] == "h264"
    assert result.data["duration"] == pytest.approx(3, abs=0.2)


def test_cut_errors(media, fail, tmp_path):
    out = tmp_path / "x.mp4"
    assert "넘습니다" in fail("video.cut", media["video"], out, start=10)
    assert "뒤여야" in fail("video.cut", media["video"], out, start=3, end=2)
    assert "정해 주세요" in fail("video.cut", media["video"], out)


def test_concat_mixed(media, tmp_path, go):
    srcs = [media["video"], media["silent"], media["rotated"]]
    m = probe(go("video.concat", srcs, tmp_path / "합본.mp4").outputs[0])
    assert m.duration == pytest.approx(6 + 2 + 2, abs=0.3) and (m.width, m.height) == (640, 360) and m.audio


@pytest.mark.parametrize("fmt, codec", [("mp3", "mp3"), ("m4a", "aac"), ("wav", "pcm_s16le"), ("flac", "flac"), ("opus", "opus")])
def test_extract_audio(media, tmp_path, go, fmt, codec):
    m = probe(go("video.extract-audio", media["video"], tmp_path / f"a.{fmt}", format=fmt).outputs[0])
    assert m.audio["codec_name"] == codec and not m.video and m.duration == pytest.approx(6, abs=0.15)


def test_extract_audio_copy_and_silent(media, tmp_path, go, fail):
    out = go("video.extract-audio", media["video"], str(tmp_path) + "/", format="copy").outputs[0]
    assert out.name == "영상 1.m4a"
    assert "소리가 들어 있지 않은" in fail("video.extract-audio", media["silent"], tmp_path / "x.mp3")


@pytest.mark.parametrize(
    "name, params, codec",
    [
        ("a.webm", {}, "vp9"), ("a.mkv", {"codec": "h265"}, "hevc"), ("a.mp4", {"codec": "av1"}, "av1"),
        ("a.avi", {}, "h264"), ("a.mov", {"codec": "copy"}, "h264"),
    ],
)
def test_convert(media, tmp_path, go, name, params, codec):
    m = probe(go("video.convert", media["video"], tmp_path / name, quality="small", **params).outputs[0])
    assert m.video["codec_name"] == codec and m.audio and m.duration == pytest.approx(6, abs=0.2)


def test_convert_size_fps_and_conflict(media, tmp_path, go, fail):
    m = probe(go("video.convert", media["video"], tmp_path / "a.mp4", height=180, fps=15).outputs[0])
    assert (m.width, m.height, round(m.fps)) == (320, 180, 15)
    assert "WebM" in fail("video.convert", media["video"], tmp_path / "b.webm", codec="h264")


@pytest.mark.parametrize("target", [400_000, 120_000])
def test_compress(media, tmp_path, go, target):
    out = go("video.compress", media["video"], tmp_path / "a.mp4", target=target).outputs[0]
    assert target * 0.5 < out.stat().st_size <= target


def test_compress_impossible(media, tmp_path, fail):
    assert "줄일 수는 없습니다" in fail("video.compress", media["video"], tmp_path / "a.mp4", target="5KB")


def test_crop_follows_what_you_see(media, tmp_path, go):
    m = probe(go("video.crop", media["rotated"], tmp_path / "a.mp4", rect="0,0,50%,100%").outputs[0])
    assert (m.width, m.height) == (180, 640)
    m = probe(go("video.crop", media["video"], tmp_path / "b.mp4", ratio="1:1").outputs[0])
    assert (m.width, m.height) == (360, 360)


def test_mute_gif_frames(media, tmp_path, go):
    m = probe(go("video.mute", media["video"], tmp_path / "a.mp4").outputs[0])
    assert m.video and not m.audio
    with Image.open(go("video.gif", media["video"], tmp_path / "a.gif", start=1, end=2, width=200, fps=10).outputs[0]) as im:
        assert im.size[0] == 200 and 9 <= im.n_frames <= 11
    assert len(go("video.frames", media["video"], tmp_path / "f1", every=2).outputs) == 3
    assert len(go("video.frames", media["video"], tmp_path / "f2", count=5, format="jpg").outputs) == 5


def test_snapshot_at_the_very_end(media, tmp_path, go, fail):
    assert go("video.snapshot", media["video"], tmp_path / "a.png", at=5.999).outputs[0].stat().st_size > 1000
    assert "넘는" in fail("video.snapshot", media["video"], tmp_path / "b.png", at=7)


def test_audio(media, tmp_path, go):
    tone, wav = media["tone"], media["wav24"]
    assert probe(go("audio.convert", tone, tmp_path / "a.ogg").outputs[0]).audio["codec_name"] in ("vorbis", "opus")  # FFmpeg에 libvorbis가 없으면 Opus
    cut = probe(go("audio.cut", wav, tmp_path / "b.wav", start=0.5, end=1.5).outputs[0])
    assert cut.audio["codec_name"] == "pcm_s24le" and cut.duration == pytest.approx(1, abs=0.02)  # 24비트 유지
    assert probe(go("audio.concat", [tone, wav], tmp_path / "c.mp3").outputs[0]).duration == pytest.approx(6, abs=0.15)


@pytest.mark.parametrize("name", ["tone", "video"])
def test_normalize(media, tmp_path, go, name):
    out = go("audio.normalize", media[name], tmp_path / f"a{media[name].suffix}", target="-16").outputs[0]
    assert loudness(out) == pytest.approx(-16, abs=1)
