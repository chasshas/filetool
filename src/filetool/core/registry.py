"""기능 등록부. 여기 등록된 정의에서 CLI·GUI·MCP가 모두 만들어진다."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from . import values
from .errors import FtError

Kind = Literal[
    "text", "int", "float", "bool", "choice", "time", "size", "pages", "rect", "ratio", "color", "path", "password", "map"
]

CATEGORIES = {
    "hwp": "한글",
    "pdf": "PDF",
    "office": "오피스",
    "image": "이미지",
    "video": "영상",
    "audio": "오디오",
    "files": "파일",
}


@dataclass(frozen=True)
class Param:
    name: str
    kind: Kind
    label: str
    help: str = ""
    default: Any = None
    required: bool = False
    choices: dict[str, str] | None = None
    min: float | None = None
    max: float | None = None

    @property
    def cli_name(self) -> str:
        return self.name.replace("_", "-")

    def parse(self, raw: Any) -> Any:
        if raw is None or (raw == "" and self.kind not in ("text", "password")):
            return self.default
        try:
            return self._parse(raw)
        except FtError as e:
            raise FtError(f"{self.label}({self.name}): {e}") from None
        except (TypeError, ValueError):
            raise FtError(f"{self.label}({self.name}) 값이 올바르지 않습니다: {raw}") from None

    def _parse(self, raw: Any) -> Any:
        match self.kind:
            case "int" | "float":
                if isinstance(raw, bool):
                    raise ValueError
                number = float(raw)
                if not math.isfinite(number) or (self.kind == "int" and number != int(number)):
                    raise ValueError
                if (self.min is not None and number < self.min) or (self.max is not None and number > self.max):
                    low = "" if self.min is None else f"{self.min:g}"
                    high = "" if self.max is None else f"{self.max:g}"
                    raise FtError(f"{low}~{high} 사이여야 합니다.")
                return int(number) if self.kind == "int" else number
            case "bool":
                if isinstance(raw, bool):
                    return raw
                text = str(raw).lower()
                if text in ("1", "true", "yes", "on"):
                    return True
                if text in ("0", "false", "no", "off"):
                    return False
                raise ValueError
            case "choice":
                assert self.choices
                if str(raw) not in self.choices:
                    raise FtError(f"다음 중 하나여야 합니다: {', '.join(self.choices)}")
                return str(raw)
            case "time":
                return values.parse_time(raw)
            case "size":
                return values.parse_size(raw)
            case "rect":
                return values.Rect.parse(raw)
            case "ratio":
                return values.parse_ratio(raw)
            case "color":
                return values.parse_color(raw)
            case "path":
                return Path(raw).expanduser()
            case "map":
                data = json.loads(raw) if isinstance(raw, str) else raw
                if not isinstance(data, dict):
                    raise FtError('{"이름": "값"} 형식이어야 합니다.')
                return {str(k): str(v) for k, v in data.items()}
            case _:  # text, password, pages
                return str(raw)


@dataclass(frozen=True)
class Operation:
    category: str
    name: str
    title: str
    summary: str
    accepts: tuple[str, ...]  # 확장자. 비어 있으면 모든 파일
    func: Callable
    params: tuple[Param, ...] = ()
    mode: Literal["each", "many"] = "each"  # each: 파일마다 따로, many: 전부 모아 한 번에
    min_files: int = 1
    # file: 파일 하나, folder: 파일 여러 개, data: 결과를 값으로만 돌려줌
    output: Literal["file", "folder", "data"] = "file"
    # 원본을 직접 바꾸는 기능(이름 변경)만 True
    modifies_input: bool = False

    @property
    def id(self) -> str:
        return f"{self.category}.{self.name}"

    def accepts_ext(self, ext: str) -> bool:
        return not self.accepts or ext in self.accepts

    def parse_params(self, raw: dict[str, Any]) -> dict[str, Any]:
        known = {p.name: p for p in self.params}
        raw = {k.replace("-", "_"): v for k, v in raw.items()}
        if unknown := set(raw) - set(known):
            raise FtError(
                f"{self.id}에 없는 옵션입니다: {', '.join(sorted(unknown))}. "
                f"쓸 수 있는 옵션: {', '.join(known) or '없음'}"
            )
        parsed = {}
        for name, param in known.items():
            value = param.parse(raw.get(name))
            if param.required and value in (None, ""):
                raise FtError(f"{param.label}({name}) 값이 필요합니다. {param.help}".rstrip())
            parsed[name] = value
        return parsed


@dataclass
class Registry:
    operations: dict[str, Operation] = field(default_factory=dict)

    def get(self, op_id: str) -> Operation:
        try:
            return self.operations[op_id]
        except KeyError:
            raise FtError(f"없는 기능입니다: {op_id}") from None

    def by_category(self, category: str) -> list[Operation]:
        return [op for op in self.operations.values() if op.category == category]


REGISTRY = Registry()


def operation(category: str, name: str, title: str, summary: str, accepts=(), params=(), **kw):
    def register(func: Callable) -> Callable:
        op = Operation(category, name, title, summary, tuple(accepts), func, tuple(params), **kw)
        assert category in CATEGORIES and op.id not in REGISTRY.operations, op.id
        REGISTRY.operations[op.id] = op
        return func

    return register


def load_all() -> Registry:
    from filetool.ops import audio, files, hwp, image, office, pdf, video  # noqa: F401

    return REGISTRY
