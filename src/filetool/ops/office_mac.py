"""macOS의 오피스 → PDF. 설치된 Microsoft Office를 AppleScript로 움직인다."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from filetool.core import config
from filetool.core.context import Context
from filetool.core.errors import Cancelled, FtError
from filetool.core.process import run_tool

# Office는 샌드박스 앱이라 경로를 글자로 넘기면 '파일 접근 허용' 창이 뜬다. 파일 참조(POSIX file)로 넘기고,
# PDF도 빈 파일을 먼저 만들어 참조로 넘기면 묻지 않는다.
_TIMEOUT = 600
_APPS = {"word": "Microsoft Word", "excel": "Microsoft Excel", "powerpoint": "Microsoft PowerPoint"}

# 앱마다: (문서 모음, 여는 문장, PDF로 저장하는 문장)
_STEPS = {
    "word": (
        "documents",
        'open inFile password document "no-password"',
        "save as document docName file name outFile file format format PDF",
    ),
    "excel": (
        "workbooks",
        'open inFile',
        "save workbook as workbook docName filename outFile file format PDF file format",
    ),
    "powerpoint": (
        "presentations",
        "open inFile",
        "save presentation docName in outFile as save as PDF",
    ),
}

_SCRIPT = """\
on run argv
    set inFile to POSIX file (item 1 of argv)
    set outFile to POSIX file (item 2 of argv)
    set docName to item 3 of argv
    set wasRunning to application "{app}" is running
    tell application "{app}"
        with timeout of {timeout} seconds
            set oldSecurity to automation security
            -- 매크로를 막지 못하면 문서를 열지 않는다.
            set automation security to msoAutomationSecurityForceDisable
            if automation security is not msoAutomationSecurityForceDisable then error "매크로를 막을 수 없습니다."
            try
                {open}
                {save}
                close {one} docName saving no
                set automation security to oldSecurity
            on error errText number errNum
                try
                    close {one} docName saving no
                end try
                set automation security to oldSecurity
                if not wasRunning and (count of {many}) is 0 then quit
                error errText number errNum
            end try
            if not wasRunning and (count of {many}) is 0 then quit
        end timeout
    end tell
end run
"""

# 취소하면 우리가 연 문서만 닫는다. 사용자가 열어 둔 문서는 건드리지 않는다.
_CLOSE = """\
on run argv
    if application "{app}" is running then
        tell application "{app}"
            try
                close {one} (item 1 of argv) saving no
            end try
            if (item 2 of argv) is "quit" and (count of {many}) is 0 then quit
        end tell
    end if
end run
"""


def script(kind: str) -> str:
    many, opening, saving = _STEPS[kind]
    return _SCRIPT.format(app=_APPS[kind], many=many, one=many[:-1], open=opening, save=saving, timeout=_TIMEOUT)


def _explain(app: str, stderr: str) -> str:
    text = " ".join(stderr.split())
    if "-1743" in text:
        return f"{app}을(를) 조작할 권한이 없습니다. 시스템 설정 > 개인정보 보호 및 보안 > 자동화에서 허용해 주세요."
    if "-1712" in text:
        return f"{app}이(가) {_TIMEOUT // 60}분 넘게 응답하지 않아 중단했습니다. 열려 있는 안내 창이 없는지 확인해 주세요."
    return f"Office에서 변환하지 못했습니다: {text.rpartition('execution error: ')[2]}"


def _running(app: str) -> bool:
    done = run_tool(None, ["/usr/bin/osascript", "-e", f'application "{app}" is running'])
    return done.stdout.strip() == "true"


def convert(ctx: Context, src: Path, out: Path, kind: str) -> None:
    app = _APPS[kind]
    if not Path(f"/Applications/{app}.app").exists():
        raise FtError(f"{app}을(를) 실행할 수 없습니다. Microsoft Office가 설치되어 있어야 합니다.")
    work = config.home() / "office" / uuid.uuid4().hex
    work.mkdir(parents=True)
    try:
        ext = src.suffix.lower()
        staged = work / f"ft-{work.name[:8]}{ext}"  # 열려 있는 문서와 이름이 겹치지 않게
        if ext == ".csv":
            from .files import _decode

            text, _ = _decode(src.read_bytes(), "auto")  # Mac의 Excel은 EUC-KR을 알아보지 못한다
            staged.write_text(text.removeprefix("\ufeff"), encoding="utf-8-sig", newline="")
        else:
            shutil.copyfile(src, staged)
        made = work / f"{staged.stem}.pdf"
        made.touch()
        was_running = _running(app)
        ctx.check()
        try:
            done = run_tool(ctx, ["/usr/bin/osascript", "-", staged, made, staged.name], stdin=script(kind))
        except Cancelled:
            many = _STEPS[kind][0]
            close = _CLOSE.format(app=app, many=many, one=many[:-1])
            run_tool(None, ["/usr/bin/osascript", "-", staged.name, "" if was_running else "quit"], stdin=close)
            raise
        if done.returncode:
            raise FtError(_explain(app, done.stderr))
        if not made.stat().st_size:
            raise FtError("Office에서 PDF를 만들지 못했습니다.")
        shutil.copyfile(made, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
