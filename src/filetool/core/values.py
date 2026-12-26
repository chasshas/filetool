"""문자열로 들어온 옵션 값을 해석한다. CLI·GUI·MCP가 같은 표기를 쓴다."""

from __future__ import annotations

import re
from dataclasses import dataclass

from PIL import ImageColor

from .errors import FtError


def parse_time(value: str | int | float) -> float:
    """'90', '1:30', '01:02:03.5', '1m30s' → 초."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
    else:
        text = str(value).strip().lower()
        if re.fullmatch(r"\d+(\.\d+)?", text):
            seconds = float(text)
        elif re.fullmatch(r"\d+(:[0-5]?\d){1,2}(\.\d+)?", text):
            seconds = 0.0
            for part in text.split(":"):
                seconds = seconds * 60 + float(part)
        elif text and (
            m := re.fullmatch(r"(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+(?:\.\d+)?)s)?", text)
        ):
            h, mnt, s = m.groups()
            seconds = int(h or 0) * 3600 + int(mnt or 0) * 60 + float(s or 0)
        else:
            raise FtError(f"시간 형식을 알 수 없습니다: {value} (예: 90, 1:30, 01:02:03.5)")
    if not 0 <= seconds < 10**7:
        raise FtError(f"시간 범위가 올바르지 않습니다: {value}")
    return seconds


def format_time(seconds: float) -> str:
    total_ms = round(seconds * 1000)
    h, rest = divmod(total_ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    base = f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"
    return f"{base}.{ms:03}".rstrip("0").rstrip(".") if ms else base


_UNITS = {"": 1, "b": 1, "k": 10**3, "kb": 10**3, "m": 10**6, "mb": 10**6, "g": 10**9, "gb": 10**9}


def parse_size(value: str | int | float) -> int:
    """'10MB' → 바이트. 1MB를 100만 바이트로 봐서, 어느 기준의 업로드 제한에도 걸리지 않게 한다."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        size = int(value)
    else:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z]*)", str(value).strip().lower())
        if not m or m[2] not in _UNITS:
            raise FtError(f"용량 형식을 알 수 없습니다: {value} (예: 500KB, 10MB)")
        size = int(float(m[1]) * _UNITS[m[2]])
    if size <= 0:
        raise FtError("용량은 0보다 커야 합니다.")
    return size


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000 or unit == "GB":
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1000
    raise AssertionError


def parse_pages(spec: str, count: int, *, unique: bool = False) -> list[int]:
    """'1-3,5,8-' 같은 쪽 표기 → 0부터 시작하는 번호 목록. '5-1'처럼 거꾸로도 된다."""
    text = str(spec).replace(" ", "").lower()
    if text in ("", "all", "전체"):
        return list(range(count))
    pages: list[int] = []
    for part in text.split(","):
        m = re.fullmatch(r"(\d+|last)?(-)?(\d+|last)?", part)
        if not part or not m or not (m[1] or m[3]):
            raise FtError(f"쪽 표기를 알 수 없습니다: {part or spec} (예: 1-3,5,8-)")
        first = _page(m[1], 1, count)
        last = _page(m[3], count, count) if m[2] else first
        for n in (first, last):
            if not 1 <= n <= count:
                raise FtError(f"{n}쪽은 없습니다. 이 문서는 {count}쪽입니다.")
        step = 1 if last >= first else -1
        pages.extend(n - 1 for n in range(first, last + step, step))
        if len(pages) > 200_000:
            raise FtError("쪽 지정이 너무 많습니다.")
    return list(dict.fromkeys(pages)) if unique else pages


def _page(token: str | None, default: int, count: int) -> int:
    if token is None:
        return default
    return count if token == "last" else int(token)


@dataclass(frozen=True)
class Rect:
    """자르기 영역. 각 값은 (숫자, 퍼센트인가)."""

    values: tuple[tuple[float, bool], ...]

    @classmethod
    def parse(cls, value: str) -> Rect:
        parts = [p.strip() for p in str(value).split(",")]
        if len(parts) != 4:
            raise FtError("영역은 'x,y,너비,높이' 네 값으로 적어 주세요 (예: 0,0,800,600 또는 10%,10%,80%,80%).")
        parsed = []
        for part in parts:
            m = re.fullmatch(r"(\d+(?:\.\d+)?)(%?)", part)
            if not m:
                raise FtError(f"영역 값을 알 수 없습니다: {part}")
            parsed.append((float(m[1]), bool(m[2])))
        return cls(tuple(parsed))

    def to_pixels(self, width: int, height: int, *, even: bool = False) -> tuple[int, int, int, int]:
        sizes = (width, height, width, height)
        x, y, w, h = (
            round(v * size / 100) if pct else round(v)
            for (v, pct), size in zip(self.values, sizes)
        )
        # 퍼센트 반올림으로 1픽셀 넘치는 것만 봐주고, 그 이상 벗어나면 알린다.
        if x + w == width + 1:
            w -= 1
        if y + h == height + 1:
            h -= 1
        if even:
            x, y, w, h = x // 2 * 2, y // 2 * 2, w // 2 * 2, h // 2 * 2
        if w < 1 or h < 1 or x + w > width or y + h > height:
            raise FtError(f"자르기 영역이 원본 크기({width}×{height})를 벗어났습니다.")
        return x, y, w, h


def parse_ratio(value: str) -> float:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[:/x]\s*(\d+(?:\.\d+)?)\s*", str(value))
    if not m or float(m[1]) <= 0 or float(m[2]) <= 0:
        raise FtError(f"비율을 알 수 없습니다: {value} (예: 1:1, 16:9)")
    return float(m[1]) / float(m[2])


def centered_crop(width: int, height: int, ratio: float) -> tuple[int, int, int, int]:
    if width / height > ratio:
        w, h = max(1, round(height * ratio)), height
    else:
        w, h = width, max(1, round(width / ratio))
    return (width - w) // 2, (height - h) // 2, w, h


def parse_color(value: str) -> tuple[int, int, int]:
    try:
        return ImageColor.getrgb(str(value).strip())[:3]
    except ValueError:
        raise FtError(f"색을 알 수 없습니다: {value} (예: #ff0000, red)") from None
