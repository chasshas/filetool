"""화면과 엔진을 잇는 작은 서버. 이 PC 안에서만, 이 프로그램의 창에서만 접속된다."""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Callable
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from filetool.core import inspect, media
from filetool.core.context import Context, OutputSpec
from filetool.core.errors import FtError
from filetool.core.formats import KINDS, ext_of, kind_of
from filetool.core.jobs import JobManager
from filetool.core.registry import CATEGORIES, load_all
from filetool.core.runner import run

WEB = Path(__file__).parent / "web"
_OPENABLE = {*sum(KINDS.values(), ()), "txt", "csv", "md", "srt", "json"} - {"iso"}
_TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml", ".mkv": "video/x-matroska"}

# 창이 있어야 하는 일(파일 고르기). 창 없이 브라우저로 열면 쓸 수 없다.
Picker = Callable[[str], list[str] | None]


class App:
    def __init__(self, picker: Picker | None = None) -> None:
        self.token = secrets.token_urlsafe(24)
        self.jobs = JobManager()
        self.picker = picker
        self.initial: list[str] = []
        self.known: set[str] = set()  # 사용자가 넣었거나 결과로 나온 파일만 화면에 내보낸다
        self.temp = Path(tempfile.mkdtemp(prefix="filetool-gui-"))
        self._thumbs: OrderedDict[tuple, bytes] = OrderedDict()
        self._lock = threading.Lock()
        self._proxy_locks: dict[str, threading.Lock] = {}

    def close(self) -> None:
        self.jobs.shutdown()
        shutil.rmtree(self.temp, ignore_errors=True)

    def allowed(self, path: str) -> Path:
        if path not in self.known:
            raise FtError("목록에 없는 파일입니다.")
        found = Path(path)
        if not found.exists():
            raise FtError(f"파일이 없어졌습니다: {found.name}")
        return found

    # ── 화면에서 부르는 기능 ──────────────────────────────

    def catalog(self, _: dict) -> dict:
        ops = []
        for op in load_all().operations.values():
            params = [
                {
                    "name": p.name, "kind": p.kind, "label": p.label, "help": p.help, "required": p.required,
                    "default": "#%02x%02x%02x" % p.default if p.kind == "color" else p.default,
                    "choices": list(p.choices.items()) if p.choices else None, "min": p.min, "max": p.max,
                }
                for p in op.params
            ]
            ops.append(
                {
                    "id": op.id, "category": op.category, "title": op.title, "summary": op.summary,
                    "accepts": op.accepts, "mode": op.mode, "min": op.min_files, "output": op.output, "params": params,
                }
            )
        return {
            "categories": CATEGORIES, "operations": ops, "canPick": self.picker is not None, "initial": self.initial,
        }

    def add(self, body: dict) -> dict:
        files, errors = [], []
        for raw in body["paths"]:
            path = Path(raw.strip().strip('"')).expanduser().resolve()
            if not path.exists():
                errors.append(f"파일이 없습니다: {raw}")
                continue
            self.known.add(str(path))
            folder = path.is_dir()
            files.append(
                {
                    "path": str(path), "name": path.name, "ext": "" if folder else ext_of(path),
                    "kind": "folder" if folder else kind_of(path), "size": 0 if folder else path.stat().st_size,
                    "modified": path.stat().st_mtime_ns,
                }
            )
        return {"files": files, "errors": errors}

    def info(self, body: dict) -> dict:
        path = self.allowed(body["path"])
        return {} if path.is_dir() else inspect.file_info(path)

    def pick(self, body: dict) -> dict:
        if not self.picker:
            raise FtError("이 창에서는 파일 고르기를 쓸 수 없습니다.")
        return {"paths": self.picker(body["what"]) or []}

    def run(self, body: dict) -> dict:
        inputs = [str(self.allowed(p)) for p in body["inputs"]]
        folder = body.get("folder")
        output = None
        if folder and load_all().get(body["op"]).output != "data":
            output = str(Path(folder)) + os.sep
            if load_all().get(body["op"]).output == "folder" and len(inputs) == 1:
                output = str(Path(folder) / Path(inputs[0]).stem)
        return {"id": self.jobs.submit(body["op"], inputs, body["params"], output=output).id}

    def try_now(self, body: dict) -> dict:
        """값만 돌려주는 가벼운 기능을 바로 실행한다 (이름 변경 미리보기, 누름틀 목록)."""
        op = load_all().get(body["op"])
        params = dict(body.get("params") or {})
        if op.output != "data" or op.id == "files.undo-rename":
            raise FtError("바로 실행할 수 없는 기능입니다.")
        if op.modifies_input:
            params["apply"] = False
        item = run(op.id, [self.allowed(p) for p in body["inputs"]], params).items[0]
        if item.error:
            raise FtError(item.error)
        return {"data": item.data, "message": item.message}

    def job_list(self, _: dict) -> dict:
        jobs = self.jobs.all()
        for job in jobs:
            if job.report and job.finished.is_set():
                self.known.update(str(p) for p in job.report.outputs)
        return {"jobs": [j.to_json() for j in reversed(jobs)]}

    def cancel(self, body: dict) -> dict:
        self.jobs.get(body["id"]).cancel.set()
        return {}

    def open(self, body: dict) -> dict:
        path = self.allowed(body["path"])
        reveal = bool(body.get("reveal")) or ext_of(path) not in _OPENABLE
        if sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", *(["-R"] if reveal else []), str(path)])
        elif reveal:
            subprocess.Popen(f'explorer.exe /select,"{path}"')
        else:
            os.startfile(path)
        return {}

    # ── 그림과 재생 ───────────────────────────────────

    def thumb(self, query: dict) -> tuple[bytes, str]:
        path = self.allowed(query["path"])
        page, at = int(query.get("page", 1)), float(query.get("at", 0))
        side = min(2400, max(32, int(query.get("side", 240))))
        key = (str(path), path.stat().st_mtime_ns, page, at, side)
        with self._lock:
            if key in self._thumbs:
                self._thumbs.move_to_end(key)
                return self._thumbs[key], "image/png"
        data = inspect.preview(path, page=page, at=at, max_side=side)
        with self._lock:
            self._thumbs[key] = data
            while sum(map(len, self._thumbs.values())) > 120_000_000:
                self._thumbs.popitem(last=False)
        return data, "image/png"

    def proxy(self, path: Path) -> Path:
        """창에서 바로 재생되지 않는 형식(AVI, HEVC 등)은 작은 미리보기 영상을 만들어 보여 준다."""
        key = hashlib.sha1(f"{path}|{path.stat().st_mtime_ns}".encode()).hexdigest()[:16]
        with self._lock:
            lock = self._proxy_locks.setdefault(key, threading.Lock())
        with lock:
            found = media.probe(path)
            out = self.temp / f"{key}.{'mp4' if found.video else 'm4a'}"
            if not out.exists():
                part = out.with_name(f"part-{out.name}")
                video = ["-vf", "scale=-2:'min(480,ih)',format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-g", 30]
                args = ["-i", path, *(video if found.video else ["-vn"]), "-c:a", "aac", "-sn", "-movflags", "+faststart", part]
                media.ffmpeg(Context(OutputSpec(), []), args)
                part.rename(out)
            return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    app: App
    port: int

    API = {
        "catalog": App.catalog, "add": App.add, "info": App.info, "pick": App.pick, "run": App.run, "try": App.try_now,
        "jobs": App.job_list, "cancel": App.cancel, "open": App.open,
    }

    def log_message(self, *args) -> None:
        pass

    def _trusted(self) -> bool:
        host = f"127.0.0.1:{self.port}"
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get(f"ft{self.port}")
        return (
            self.headers.get("Host") == host
            and self.headers.get("Origin") in (None, f"http://{host}")
            and cookie is not None
            and secrets.compare_digest(cookie.value, self.app.token)
        )

    def _send(self, status: int, data: bytes, kind: str, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in ({"Cache-Control": "no-store"} | (headers or {})).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, status: int, value) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _guard(self, work: Callable[[], None]) -> None:
        try:
            work()
        except (ConnectionError, TimeoutError):
            self.close_connection = True  # 재생 위치를 옮기면 브라우저가 연결을 끊는다
        except FtError as e:
            self._json(400, {"error": str(e)})
        except (KeyError, ValueError, TypeError) as e:
            self._json(400, {"error": f"잘못된 요청입니다: {e}"})
        except Exception as e:
            logging.getLogger("filetool").exception("요청 실패: %s", self.path)
            self._json(500, {"error": f"처리하지 못했습니다: {type(e).__name__}: {e}"})

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        if not self._trusted() or not self.headers.get("Content-Type", "").startswith("application/json") or size > 5_000_000:
            self.close_connection = True
            return self._json(403, {"error": "허용하지 않은 요청입니다."})
        raw = self.rfile.read(size)
        name = urlsplit(self.path).path.removeprefix("/api/")
        if name not in self.API:
            return self._json(404, {"error": "없는 주소입니다."})
        self._guard(lambda: self._json(200, self.API[name](self.app, json.loads(raw or b"{}"))))

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/" and self.headers.get("Host") == f"127.0.0.1:{self.port}":
            if secrets.compare_digest(query.get("t", ""), self.app.token):
                # 열쇠를 주소에서 치우고 쿠키로 옮긴다.
                cookie = f"ft{self.port}={self.app.token}; HttpOnly; SameSite=Strict; Path=/"
                return self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})
        if not self._trusted():
            return self._send(403, "이 주소는 프로그램 창에서만 열 수 있습니다.".encode(), "text/plain; charset=utf-8")
        match url.path:
            case "/thumb":
                self._guard(lambda: self._send(200, *self.app.thumb(query), {"Cache-Control": "private, max-age=3600"}))
            case "/media":
                self._guard(lambda: self._file(self.app.allowed(query["path"])))
            case "/proxy":
                self._guard(lambda: self._file(self.app.proxy(self.app.allowed(query["path"]))))
            case _:
                self._static(url.path)

    do_HEAD = do_GET

    def _static(self, path: str) -> None:
        name = "index.html" if path == "/" else path.lstrip("/")
        if name not in {p.name for p in WEB.iterdir()}:
            return self._send(404, b"", "text/plain")
        kind = _TYPES.get(Path(name).suffix, "application/octet-stream")
        policy = (
            "default-src 'none'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        self._send(200, (WEB / name).read_bytes(), f"{kind}; charset=utf-8", {"Content-Security-Policy": policy})

    def _file(self, path: Path) -> None:
        """영상에서 원하는 곳으로 건너뛸 수 있게 일부만 요청하는 것(Range)을 지원한다."""
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        spec = self.headers.get("Range", "")
        if spec.startswith("bytes=") and "," not in spec:
            first, _, last = spec[6:].partition("-")
            if first:
                start, end = int(first), min(int(last), size - 1) if last else size - 1
            else:
                start = max(0, size - int(last))
            if start > end:
                return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", _TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        left = end - start + 1
        with path.open("rb") as f:
            f.seek(start)
            while left and (block := f.read(min(1 << 18, left))):
                self.wfile.write(block)
                left -= len(block)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def start(app: App) -> tuple[_Server, str]:
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = _Server(("127.0.0.1", 0), handler)
    handler.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{handler.port}/?t={app.token}"
