"""작업 하나의 실행 환경: 진행률, 취소, 안전한 출력."""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import sys
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .errors import Cancelled, FtError

ProgressFn = Callable[[float, str], None]


def same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def rename_exclusive(src: Path, dst: Path) -> None:
    """이름을 바꾸되 대상이 있으면 FileExistsError. POSIX의 rename은 말없이 덮어쓴다."""
    if sys.platform == "win32":
        return os.rename(src, dst)
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        if not libc.renamex_np(os.fsencode(src), os.fsencode(dst), 0x4):  # RENAME_EXCL
            return
        code = ctypes.get_errno()
        if code not in (errno.ENOTSUP, errno.EINVAL):
            raise OSError(code, os.strerror(code), str(src), None, str(dst))
    # 지원하지 않는 디스크(exFAT, 네트워크)는 확인하고 바꾼다. 대소문자만 바꾸는 경우는 허용한다.
    if os.path.lexists(dst) and not os.path.samefile(src, dst):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dst))
    os.rename(src, dst)


def unique_path(path: Path, taken: set[Path] = frozenset()) -> Path:
    """이미 있으면 '이름 (2).확장자'처럼 비어 있는 이름을 고른다."""
    candidate, n = path, 2
    while candidate.exists() or candidate in taken:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


@dataclass
class OutputSpec:
    """사용자가 고른 저장 위치."""

    path: Path | None = None
    is_dir: bool = False
    overwrite: bool = False


@dataclass
class _Pending:
    staged: Path
    target: Path
    exact: bool  # 사용자가 이름까지 정했는가
    folder: bool = False


@dataclass
class Context:
    """결과는 숨김 임시 폴더에 먼저 쓰고, 성공했을 때만 제자리로 옮긴다."""

    output: OutputSpec
    protected: list[Path]
    cancel: threading.Event = field(default_factory=threading.Event)
    on_progress: ProgressFn = lambda fraction, message: None
    data: dict = field(default_factory=dict)
    message: str = ""
    outputs: list[Path] = field(default_factory=list)  # 임시 폴더를 거치지 않고 생긴 결과(이름 변경)
    _pending: list[_Pending] = field(default_factory=list)
    _staging: dict[Path, Path] = field(default_factory=dict)

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled

    def progress(self, fraction: float, message: str = "") -> None:
        self.check()
        self.on_progress(min(max(fraction, 0.0), 1.0), message)

    @property
    def requested_ext(self) -> str | None:
        """-o로 지정한 파일 이름의 확장자."""
        if self.output.path is None or self.output.is_dir:
            return None
        return self.output.path.suffix.lower().lstrip(".") or None

    def _stage_dir(self, parent: Path) -> Path:
        if parent not in self._staging:
            parent.mkdir(parents=True, exist_ok=True)
            stage = parent / f".filetool-{uuid.uuid4().hex[:8]}"
            stage.mkdir()
            self._staging[parent] = stage
        return self._staging[parent]

    def scratch(self, src: Path) -> Path:
        """작업이 끝나면 지워지는 임시 폴더."""
        path = self._stage_dir(self._parent(src)) / f"tmp-{uuid.uuid4().hex[:6]}"
        path.mkdir()
        return path

    def _parent(self, src: Path) -> Path:
        spec = self.output
        if spec.path is None:
            return src.parent
        return spec.path if spec.is_dir else spec.path.parent

    def out(self, src: Path, suffix: str, ext: str) -> Path:
        """결과 파일 하나의 임시 경로. 최종 이름은 '원본_suffix.ext'이거나 -o로 정한 이름."""
        spec = self.output
        if spec.path is not None and not spec.is_dir:
            target, exact = spec.path, True
            if not target.suffix:
                target = target.with_name(f"{target.name}.{ext}")
            elif not _same_ext(target.suffix, ext):
                raise FtError(f"결과 파일의 확장자는 .{ext}여야 합니다: {target.name}")
            if any(same_file(target, p) for p in self.protected):
                raise FtError(f"원본과 같은 파일에는 저장할 수 없습니다: {target}")
            if target.exists() and not spec.overwrite:
                raise FtError(f"이미 있는 파일입니다: {target}")
        else:
            name = f"{src.stem}_{suffix}" if suffix else src.stem
            target, exact = self._parent(src) / f"{name}.{ext}", False
        staged = self._stage_dir(target.parent) / f"{uuid.uuid4().hex[:6]}.{ext}"
        self._pending.append(_Pending(staged, target, exact))
        return staged

    def out_folder(self, src: Path, suffix: str) -> Path:
        """결과 파일 여러 개를 담을 임시 폴더."""
        spec = self.output
        if spec.path is not None:
            if spec.path.is_file():
                raise FtError(f"폴더가 와야 할 자리에 파일이 있습니다: {spec.path}")
            target, exact = spec.path, True
        else:
            target, exact = src.parent / f"{src.stem}_{suffix}", False
        staged = self._stage_dir(target.parent) / uuid.uuid4().hex[:6]
        staged.mkdir()
        self._pending.append(_Pending(staged, target, exact, folder=True))
        return staged

    def commit(self) -> list[Path]:
        """임시 결과를 최종 위치로 옮긴다. 이미 있는 파일은 건드리지 않는다."""
        self.check()
        done = list(self.outputs)
        for item in self._pending:
            if item.folder:
                done.extend(self._commit_folder(item))
            else:
                if not item.staged.is_file():
                    raise FtError("결과 파일이 만들어지지 않았습니다.")
                done.append(self._move(item.staged, item.target, item.exact))
        return done

    def _move(self, staged: Path, target: Path, exact: bool) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        if exact and self.output.overwrite:
            os.replace(staged, target)
            return target
        while True:
            final = target if exact else unique_path(target)
            try:
                rename_exclusive(staged, final)
                return final
            except FileExistsError:
                if exact:
                    raise FtError(f"이미 있는 파일입니다: {target}") from None

    def _commit_folder(self, item: _Pending) -> list[Path]:
        files = sorted((p for p in item.staged.rglob("*")), key=lambda p: natural_key(str(p.relative_to(item.staged))))
        if not any(p.is_file() for p in files):
            raise FtError("만들어진 결과가 없습니다.")
        relative = [p.relative_to(item.staged) for p in files if p.is_file()]
        if not item.target.exists() or not item.exact:
            folder = self._move(item.staged, item.target, item.exact)
            return [folder / r for r in relative]
        done = []
        for path in files:
            rel = path.relative_to(item.staged)
            if path.is_dir():
                (item.target / rel).mkdir(parents=True, exist_ok=True)
            else:
                done.append(self._move(path, item.target / rel, exact=False))
        return done

    def cleanup(self) -> None:
        for stage in self._staging.values():
            shutil.rmtree(stage, ignore_errors=True)


def natural_key(text: str) -> list:
    import re

    return [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", text) if t]


def _same_ext(a: str, b: str) -> bool:
    alias = {"jpeg": "jpg", "tif": "tiff", "heif": "heic", "aif": "aiff"}
    a, b = a.lower().lstrip("."), b.lower().lstrip(".")
    return alias.get(a, a) == alias.get(b, b)
