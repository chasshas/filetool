"""오피스 문서 기능 (설치된 Microsoft Office)."""

from __future__ import annotations

import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from filetool.core import formats
from filetool.core.context import Context
from filetool.core.errors import FtError
from filetool.core.formats import ext_of
from filetool.core.registry import operation

from . import office_mac

_LOCK = threading.Lock()  # Office는 한 번에 한 문서씩 다룬다
_WORD = ("docx", "doc", "rtf", "odt")
_EXCEL = ("xlsx", "xls", "xlsm", "csv")
_TIMEOUT = 600
_NO_MACROS = 3  # msoAutomationSecurityForceDisable
_FAKE_PASSWORD = "no-password"  # 암호 문서에서 입력 창이 떠서 멈추는 대신 오류가 나게 한다


@contextmanager
def _com():
    if sys.platform != "win32":
        raise FtError("오피스 변환은 Windows에서만 됩니다.")
    import pythoncom

    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def _pids(exe: str) -> set[int]:
    import pywintypes
    import win32api
    import win32con
    import win32process

    found = set()
    for pid in win32process.EnumProcesses():
        try:
            handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ, False, pid)
            if win32process.GetModuleFileNameEx(handle, 0).lower().endswith(f"\\{exe}"):
                found.add(pid)
        except pywintypes.error:
            continue  # 권한이 없는 시스템 프로세스
    return found


@contextmanager
def _app(ctx: Context, name: str, exe: str):
    """Office 프로그램을 새로 띄운다. 취소하거나 너무 오래 멈춰 있으면 띄운 것만 강제로 끈다."""
    import pywintypes
    import win32api
    import win32com.client
    import win32con

    title = name.partition(".")[0]
    before = _pids(exe)
    try:
        app = win32com.client.DispatchEx(name)
    except pywintypes.com_error:
        raise FtError(f"{title}을(를) 실행할 수 없습니다. Microsoft Office가 설치되어 있어야 합니다.") from None
    started = _pids(exe) - before
    finished = threading.Event()
    stopped: list[str] = []

    def watch() -> None:
        deadline = time.monotonic() + _TIMEOUT
        while not finished.wait(0.3):
            if ctx.cancel.is_set() or time.monotonic() > deadline:
                # 사용자가 직접 연 창일 수 있으면 끄지 않는다.
                if len(started) == 1:
                    stopped.append("취소" if ctx.cancel.is_set() else "시간 초과")
                    win32api.TerminateProcess(win32api.OpenProcess(win32con.PROCESS_TERMINATE, False, *started), 1)
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        yield app
    except Exception:  # 강제로 끈 뒤에는 com_error 말고도 여러 오류가 이어진다
        ctx.check()
        if stopped:
            raise FtError(f"{title}이(가) {_TIMEOUT // 60}분 넘게 응답하지 않아 중단했습니다.") from None
        raise
    finally:
        finished.set()


def _word(app, src: Path, out: Path) -> None:
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = _NO_MACROS
        # 파일, 변환 확인, 읽기 전용, 최근 목록에 추가, 문서 암호
        doc = app.Documents.Open(str(src), False, True, False, _FAKE_PASSWORD)
        try:
            doc.ExportAsFixedFormat(str(out), 17)
        finally:
            doc.Close(0)
    finally:
        app.Quit(0)


def _excel(app, src: Path, out: Path) -> None:
    try:
        app.Visible = False
        app.DisplayAlerts = False
        app.AutomationSecurity = _NO_MACROS
        # 파일, 링크 갱신 안 함, 읽기 전용, 구분 기호(기본), 암호.
        # 이름 붙은 인자로 넘기면 암호가 전달되지 않아 입력 창이 뜬 채 멈춘다.
        book = app.Workbooks.Open(str(src), 0, True, 5, _FAKE_PASSWORD)
        try:
            book.ExportAsFixedFormat(0, str(out))
        finally:
            book.Close(False)
    finally:
        app.Quit()


def _powerpoint(app, src: Path, out: Path) -> None:
    # PowerPoint는 프로그램이 하나만 떠서 사용자가 열어 둔 창과 섞인다. 다른 문서가 열려 있으면 끄지 않는다.
    try:
        app.AutomationSecurity = _NO_MACROS
        # '파일::암호::' 표기를 쓰면 암호 문서에서 입력 창 대신 오류가 난다.
        deck = app.Presentations.Open(f"{src}::{_FAKE_PASSWORD}::", True, False, False)
        try:
            deck.SaveAs(str(out), 32)
        finally:
            deck.Close()
    finally:
        if app.Presentations.Count == 0:
            app.Quit()


@operation(
    "office", "to-pdf", "오피스 → PDF", "Word·Excel·PowerPoint 문서를 PDF로 바꿉니다. 설치된 Office를 씁니다.", formats.OFFICE,
)
def to_pdf(ctx: Context, src: Path) -> None:
    ext, out = ext_of(src), ctx.out(src, "", "pdf")
    with src.open("rb") as f:
        # 새 형식(docx 등)은 원래 ZIP인데, 암호를 걸면 다른 구조로 바뀐다.
        if ext.endswith("x") and f.read(4) == b"\xd0\xcf\x11\xe0":
            raise FtError("암호가 걸린 문서입니다. Office에서 암호를 푼 뒤 다시 시도해 주세요.")
    convert, name, exe = (
        (_word, "Word.Application", "winword.exe") if ext in _WORD
        else (_excel, "Excel.Application", "excel.exe") if ext in _EXCEL
        else (_powerpoint, "PowerPoint.Application", "powerpnt.exe")
    )
    ctx.progress(0.1, "Office에서 여는 중")
    if sys.platform == "darwin":
        kind = "word" if ext in _WORD else "excel" if ext in _EXCEL else "powerpoint"
        with _LOCK:
            office_mac.convert(ctx, src, out, kind)
        return
    import pywintypes

    with _LOCK, _com():
        try:
            with _app(ctx, name, exe) as app:
                convert(app, src, out)
        except pywintypes.com_error as e:
            detail = (e.excepinfo[2] if e.excepinfo and e.excepinfo[2] else e.strerror) or ""
            raise FtError(f"Office에서 변환하지 못했습니다: {detail.strip()}") from None
