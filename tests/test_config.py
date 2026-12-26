import pytest
from click.testing import CliRunner

from filetool.cli import main
from filetool.core import config
from filetool.core.errors import FtError
from filetool.core.process import find_tool


def write(text, encoding="utf-8"):
    config.path().parent.mkdir(parents=True, exist_ok=True)
    config.path().write_text(text, encoding=encoding)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from filetool.ops import hwp

    for name in ("FFMPEG", "FFPROBE", "RHWP", "7Z", "WEBFONTS"):
        monkeypatch.delenv(f"FILETOOL_{name}", raising=False)
    monkeypatch.delenv("RHWP_FONT_PATH", raising=False)
    find_tool.cache_clear(), hwp._font_env.cache_clear()
    yield
    find_tool.cache_clear(), hwp._font_env.cache_clear()


def test_defaults_without_a_file():
    assert config.load() == config.Settings()


def test_reads_windows_paths_home_and_a_bom(tmp_path):
    write(f"allow = ['~', '{tmp_path}']\nwebfonts = true\n", encoding="utf-8-sig")
    settings = config.load()
    assert settings.allow[1] == tmp_path and "~" not in str(settings.allow[0])
    assert settings.webfonts is True


@pytest.mark.parametrize(
    "text", ["alow = []", "[tools]\nffmpg = 'x'", "allow = 'C:'", "webfonts = 'yes'", "tools = 1", "allow = ["]
)
def test_mistakes_name_the_file(text):
    write(text)
    with pytest.raises(FtError, match="config.toml"):
        config.load()


def test_tool_path_priority(tmp_path, monkeypatch):
    mine, theirs = tmp_path / "a.exe", tmp_path / "b.exe"
    mine.touch(), theirs.touch()
    write(f"[tools]\nffmpeg = '{mine}'\n")
    assert find_tool("ffmpeg") == mine
    find_tool.cache_clear()
    monkeypatch.setenv("FILETOOL_FFMPEG", str(theirs))
    assert find_tool("ffmpeg") == theirs


def test_missing_configured_tool_is_an_error(tmp_path):
    write(f"[tools]\nffmpeg = '{tmp_path / 'none.exe'}'\n")
    with pytest.raises(FtError, match="none.exe"):
        find_tool("ffmpeg")


def test_font_settings(tmp_path, monkeypatch):
    from filetool.ops import hwp

    write(f"font_folders = ['{tmp_path}']\nwebfonts = true\n")
    env = hwp._font_env()
    assert str(tmp_path) in env["RHWP_FONT_PATH"] and "RHWP_WEBFONT_OFFLINE" not in env
    hwp._font_env.cache_clear()
    monkeypatch.setenv("FILETOOL_WEBFONTS", "0")
    assert hwp._font_env()["RHWP_WEBFONT_OFFLINE"] == "1"


def test_template_is_valid_and_never_overwritten():
    assert CliRunner().invoke(main, ["config", "init"]).exit_code == 0
    assert config.load() == config.Settings()
    write("webfonts = true\n")
    assert CliRunner().invoke(main, ["config", "init"]).exit_code == 1
    shown = CliRunner().invoke(main, ["config"])
    assert shown.exit_code == 0 and str(config.path()) in shown.output


def test_mcp_folders_come_from_options_then_file(tmp_path, monkeypatch):
    served = []
    monkeypatch.setattr("filetool.mcp_server.serve", served.append)
    write(f"allow = ['{tmp_path}']\n")
    CliRunner().invoke(main, ["mcp"])
    CliRunner().invoke(main, ["mcp", "--allow", str(tmp_path.parent)])
    CliRunner().invoke(main, ["mcp", "--allow-all"])
    assert served == [[tmp_path], [tmp_path.parent], []]
