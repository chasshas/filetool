"""기능 실행. 입력을 검사하고, 파일마다 실행하고, 결과를 모은다."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .context import Context, OutputSpec, ProgressFn
from .errors import Cancelled, FtError
from .formats import ext_of
from .registry import Operation, load_all

log = logging.getLogger("filetool")


class PathPolicy:
    """접근할 수 있는 폴더를 제한한다. 폴더를 주지 않으면 제한이 없다."""

    def __init__(self, roots: Iterable[Path] = ()) -> None:
        self.roots = [Path(r).expanduser().resolve() for r in roots]

    def check(self, path: Path) -> Path:
        resolved = Path(path).expanduser().resolve()
        if self.roots and not any(resolved.is_relative_to(root) for root in self.roots):
            allowed = ", ".join(str(r) for r in self.roots)
            raise FtError(f"허용하지 않은 위치입니다: {resolved} (허용한 폴더: {allowed})")
        return resolved


@dataclass
class ItemResult:
    inputs: list[Path]
    outputs: list[Path] = field(default_factory=list)
    data: dict = field(default_factory=dict)
    message: str = ""
    error: str | None = None

    def to_json(self) -> dict:
        result: dict[str, Any] = {"inputs": [str(p) for p in self.inputs]}
        if self.error is not None:
            return result | {"error": self.error}
        result["outputs"] = [str(p) for p in self.outputs]
        if self.message:
            result["message"] = self.message
        if self.data:
            result["data"] = self.data
        return result


@dataclass
class Report:
    operation: str
    items: list[ItemResult]

    @property
    def ok(self) -> bool:
        return all(item.error is None for item in self.items)

    @property
    def outputs(self) -> list[Path]:
        return [p for item in self.items for p in item.outputs]

    def to_json(self) -> dict:
        return {"operation": self.operation, "ok": self.ok, "results": [i.to_json() for i in self.items]}


def run(
    op_id: str,
    inputs: Iterable[str | Path],
    params: dict[str, Any] | None = None,
    *,
    output: str | Path | None = None,
    overwrite: bool = False,
    cancel: threading.Event | None = None,
    on_progress: ProgressFn = lambda fraction, message: None,
    policy: PathPolicy | None = None,
) -> Report:
    op = load_all().get(op_id)
    policy = policy or PathPolicy()
    cancel = cancel or threading.Event()
    paths = _check_inputs(op, inputs, policy)
    parsed = op.parse_params(params or {})
    for param in op.params:
        if param.kind == "path" and parsed[param.name] is not None:
            parsed[param.name] = policy.check(parsed[param.name])
            if not parsed[param.name].is_file():
                raise FtError(f"{param.label} 파일이 없습니다: {parsed[param.name]}")

    batches = [paths] if op.mode == "many" else [[p] for p in paths]
    spec = _output_spec(op, output, overwrite, len(batches), policy)
    protected = [*paths, *(v for v in parsed.values() if isinstance(v, Path))]

    items = []
    for index, batch in enumerate(batches):
        label = batch[0].name if len(batches) > 1 else ""

        def progress(fraction: float, message: str = "", index=index, label=label) -> None:
            on_progress((index + fraction) / len(batches), " · ".join(filter(None, (label, message))))

        item_spec = spec
        if op.output == "folder" and spec.path is not None and len(batches) > 1:
            item_spec = OutputSpec(spec.path / batch[0].stem, True, overwrite)
        ctx = Context(item_spec, protected, cancel, progress)
        items.append(_run_one(op, ctx, batch, parsed))
    return Report(op.id, items)


def _run_one(op: Operation, ctx: Context, batch: list[Path], params: dict[str, Any]) -> ItemResult:
    result = ItemResult(batch)
    try:
        ctx.progress(0)
        op.func(ctx, batch if op.mode == "many" else batch[0], **params)
        result.outputs = ctx.commit()
        result.data, result.message = ctx.data, ctx.message
        ctx.on_progress(1.0, "")
    except Cancelled:
        raise
    except FtError as e:
        result.error = str(e)
    except PermissionError as e:
        result.error = f"파일에 접근할 수 없습니다. 다른 프로그램에서 열려 있는지 확인해 주세요: {e.filename or batch[0]}"
    except Exception as e:  # 파일 하나의 실패가 나머지 일괄 처리를 막지 않게 한다
        log.exception("%s 실패: %s", op.id, batch[0])
        result.error = f"처리하지 못했습니다: {type(e).__name__}: {e}"
    finally:
        ctx.cleanup()
    return result


def _check_inputs(op: Operation, inputs: Iterable[str | Path], policy: PathPolicy) -> list[Path]:
    paths = [policy.check(Path(p)) for p in inputs]
    if len(paths) < op.min_files:
        raise FtError(f"{op.title}에는 파일이 {op.min_files}개 이상 필요합니다.")
    for path in paths:
        if not path.exists():
            raise FtError(f"파일이 없습니다: {path}")
        if path.is_dir():
            if op.id != "files.compress":
                raise FtError(f"폴더는 넣을 수 없습니다: {path}")
        elif not op.accepts_ext(ext_of(path)):
            raise FtError(f"{op.title}에서 다루지 않는 형식입니다: {path.name} (가능: {', '.join(op.accepts)})")
    return paths


def _output_spec(
    op: Operation, output: str | Path | None, overwrite: bool, batches: int, policy: PathPolicy
) -> OutputSpec:
    if output is None or str(output) == "":
        return OutputSpec(overwrite=overwrite)
    if op.output == "data":
        raise FtError(f"{op.title}은(는) 파일을 만들지 않으므로 저장 위치를 받지 않습니다.")
    trailing = str(output).endswith(("/", "\\"))
    path = policy.check(Path(output))
    is_dir = op.output == "folder" or trailing or path.is_dir()
    if not is_dir and batches > 1:
        if path.suffix:
            raise FtError("파일이 여러 개일 때 저장 위치는 폴더여야 합니다.")
        is_dir = True
    return OutputSpec(path, is_dir, overwrite)


def expand_inputs(patterns: Iterable[str]) -> list[str]:
    """PowerShell은 *.pdf를 풀어 주지 않으므로 직접 푼다."""
    import glob

    from .context import natural_key

    result: list[str] = []
    for pattern in patterns:
        if any(c in pattern for c in "*?") and not Path(pattern).exists():
            matches = sorted(glob.glob(pattern), key=natural_key)
            if not matches:
                raise FtError(f"맞는 파일이 없습니다: {pattern}")
            result.extend(matches)
        else:
            result.append(pattern)
    return result


RunFn = Callable[..., Report]
