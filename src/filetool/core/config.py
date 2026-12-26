"""PC마다 다른 값. 설정 파일 하나(config.toml)에 적는다.

우선순위: 명령줄 옵션 > 환경 변수 > 설정 파일 > 자동 찾기.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import FtError

TOOLS = ("ffmpeg", "ffprobe", "rhwp", "7z")

TEMPLATE = """\
# 파일툴 설정. 필요한 줄만 맨 앞의 '#'을 지우고 고치세요. 비워 두면 자동으로 정합니다.
# 경로는 작은따옴표로 감싸서 적으세요.

# AI 연결(MCP)에서 읽고 쓸 수 있는 폴더. ft mcp에 --allow를 주면 그쪽이 우선합니다.
# allow = ['~/Documents', '~/Downloads']

# true면 PC에 없는 글꼴을 인터넷에서 받아 옵니다.
# webfonts = false

# 한글 문서에 쓸 글꼴이 더 있는 폴더. 한컴오피스 글꼴은 알아서 찾습니다.
# font_folders = ['~/글꼴']

# 프로그램 위치. 자동으로 못 찾을 때만 적으세요.
[tools]
{examples}"""

_EXAMPLES = """\
# ffmpeg = 'C:\\ffmpeg\\bin\\ffmpeg.exe'
# ffprobe = 'C:\\ffmpeg\\bin\\ffprobe.exe'
# rhwp = 'C:\\rhwp\\rhwp.exe'
# 7z = 'C:\\Program Files\\7-Zip\\7z.exe'
""" if os.name == "nt" else """\
# ffmpeg = '/opt/homebrew/bin/ffmpeg'
# ffprobe = '/opt/homebrew/bin/ffprobe'
# rhwp = '~/rhwp/rhwp'
# 7z = '/opt/homebrew/bin/7zz'
"""
TEMPLATE = TEMPLATE.replace("{examples}", _EXAMPLES)


@dataclass
class Settings:
    allow: list[Path] = field(default_factory=list)
    webfonts: bool = False
    font_folders: list[Path] = field(default_factory=list)
    tools: dict[str, Path] = field(default_factory=dict)


def home() -> Path:
    """설정과 이름 바꾸기 기록을 두는 폴더."""
    return Path(os.environ.get("FILETOOL_HOME") or Path.home() / ".filetool")


def path() -> Path:
    return home() / "config.toml"


def load() -> Settings:
    file = path()
    if not file.is_file():
        return Settings()

    def wrong(what: str) -> FtError:
        return FtError(f"설정 파일을 확인해 주세요 ({file}): {what}")

    try:
        raw = tomllib.loads(file.read_text(encoding="utf-8-sig"))  # 메모장은 BOM을 붙이기도 한다
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise wrong(str(e)) from None

    def paths(name: str) -> list[Path]:
        value = raw.get(name, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise wrong(f"{name}은(는) ['폴더', '폴더'] 모양이어야 합니다.")
        return [Path(v).expanduser() for v in value]

    if unknown := raw.keys() - {"allow", "webfonts", "font_folders", "tools"}:
        raise wrong(f"모르는 항목: {', '.join(sorted(unknown))}")
    webfonts, tools = raw.get("webfonts", False), raw.get("tools", {})
    if not isinstance(webfonts, bool):
        raise wrong("webfonts는 true 또는 false여야 합니다.")
    if not isinstance(tools, dict) or not all(isinstance(v, str) for v in tools.values()):
        raise wrong("[tools] 아래에는 이름 = '경로' 모양으로 적습니다.")
    if unknown := tools.keys() - set(TOOLS):
        raise wrong(f"모르는 프로그램: {', '.join(sorted(unknown))} (쓸 수 있는 이름: {', '.join(TOOLS)})")
    return Settings(
        paths("allow"), webfonts, paths("font_folders"),
        {name: Path(value).expanduser() for name, value in tools.items() if value},
    )


def write_template() -> Path:
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        with file.open("x", encoding="utf-8") as f:
            f.write(TEMPLATE)
    except FileExistsError:
        raise FtError(f"설정 파일이 이미 있습니다: {file}") from None
    return file
