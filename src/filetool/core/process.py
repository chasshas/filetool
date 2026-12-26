"""외부 프로그램 찾기와 실행."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from functools import cache
from pathlib import Path

from . import config
from .context import Context
from .errors import Cancelled, FtError

ROOT = Path(__file__).resolve().parents[3]

_HINTS = {
    "ffmpeg": "winget install Gyan.FFmpeg",
    "ffprobe": "winget install Gyan.FFmpeg",
    "rhwp": "프로젝트 폴더의 setup.ps1 실행",
    "7z": "winget install 7zip.7zip",
} if os.name == "nt" else {
    "ffmpeg": "brew install ffmpeg",
    "ffprobe": "brew install ffmpeg",
    "rhwp": "프로젝트 폴더의 setup.sh 실행",
    "7z": "brew install sevenzip",
}


@cache
def find_tool(name: str) -> Path:
    exe = f"{name}.exe" if os.name == "nt" else name
    override = os.environ.get(f"FILETOOL_{name.upper()}")
    if not (override and Path(override).is_file()) and (chosen := config.load().tools.get(name)):
        if not chosen.is_file():
            raise FtError(f"설정 파일에 적은 {name} 위치에 파일이 없습니다: {chosen} ({config.path()})")
        return chosen
    candidates = [
        override,
        ROOT / "engines" / "rhwp" / exe if name == "rhwp" else None,
        shutil.which(name),
        shutil.which("7zz") if name == "7z" else None,  # Homebrew의 7-Zip 이름
        Path(os.environ.get("ProgramFiles", "")) / "7-Zip" / exe if name == "7z" else None,
    ]
    if name.startswith("ff"):
        # winget으로 막 설치하면 이미 떠 있는 프로그램의 PATH에는 아직 없다.
        packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        candidates += sorted(packages.glob(f"Gyan.FFmpeg*/*/bin/{exe}"), reverse=True)
    if sys.platform == "darwin":
        # 앱에서 띄우면 PATH에 Homebrew 폴더가 없다.
        names = ("7zz", "7z") if name == "7z" else (name,)
        candidates += [Path(folder) / n for folder in ("/opt/homebrew/bin", "/usr/local/bin") for n in names]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise FtError(f"{name}을(를) 찾을 수 없습니다. 설치 방법: {_HINTS.get(name, '')}")


_job_lock = threading.Lock()


def _job_object():
    # 동시에 두 개를 만들면 버려진 쪽이 닫히면서 거기 묶인 프로세스가 꺼지므로 반드시 하나만 만든다.
    with _job_lock:
        return _create_job_object()


@cache
def _create_job_object():
    """이 프로그램이 갑자기 꺼져도 ffmpeg 등이 뒤에 남지 않게 묶어 둔다."""
    if sys.platform != "win32":
        return None
    import win32job

    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    return job


def _start(cmd: Sequence[str | Path], **kw) -> subprocess.Popen:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.Popen([str(c) for c in cmd], creationflags=flags, **kw)
    if job := _job_object():
        import pywintypes
        import win32job

        try:
            win32job.AssignProcessToJobObject(job, int(proc._handle))
        except pywintypes.error:
            pass  # 이미 끝났거나 다른 작업 개체에 묶인 경우. 정리만 못 할 뿐 실행에는 지장이 없다.
    return proc


def run_tool(
    ctx: Context | None,
    cmd: Sequence[str | Path],
    *,
    stdin: str | None = None,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
    on_line: Callable[[str], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    """출력은 UTF-8로 읽는다. 취소하면 프로세스를 끝내고 Cancelled를 던진다."""
    proc = _start(
        cmd,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **(env or {})},
        cwd=cwd,
    )
    out: list[str] = []
    err: list[str] = []

    def read_out() -> None:
        for line in proc.stdout:
            out.append(line)
            if on_line:
                on_line(line)

    readers = [
        threading.Thread(target=read_out, daemon=True),
        threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True),
    ]
    for t in readers:
        t.start()
    if stdin is not None:
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except OSError:
            pass  # 프로그램이 입력을 다 읽기 전에 끝난 경우. 종료 코드로 판단한다.
    try:
        while True:
            try:
                proc.wait(timeout=0.15)
                break
            except subprocess.TimeoutExpired:
                if ctx and ctx.cancel.is_set():
                    raise Cancelled from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for t in readers:
            t.join()
        proc.stdout.close()
        proc.stderr.close()
    return subprocess.CompletedProcess(cmd, proc.returncode, "".join(out), "".join(err))
