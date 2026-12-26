"""GUI 창."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .server import App, start


def serve_only(files=()) -> None:
    app = App()
    app.initial = [str(Path(f).resolve()) for f in files]
    server, url = start(app)
    print(url, flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        app.close()


def open_window(files=()) -> None:
    import webview
    from webview.dom import DOMEventHandler

    window = None

    def pick(what: str) -> list[str] | None:
        if what == "folder":
            return list(window.create_file_dialog(webview.FileDialog.FOLDER) or [])
        return list(window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=what == "files") or [])

    app = App(pick)
    app.initial = [str(Path(f).resolve()) for f in files]
    server, url = start(app)

    def dropped(event: dict) -> None:
        # 웹 페이지는 끌어다 놓은 파일의 실제 경로를 알 수 없어서 창 쪽에서 알려 준다.
        found = [f.get("pywebviewFullPath") for f in event.get("dataTransfer", {}).get("files", [])]
        if paths := [p for p in found if p]:
            window.run_js(f"window.addPaths({json.dumps(paths)})")

    def ready() -> None:
        window.dom.document.events.drop += DOMEventHandler(dropped, prevent_default=True)

    window = webview.create_window(
        "파일툴", url, width=1280, height=820, min_size=(960, 640), text_select=True, background_color="#f3f1ec",
    )
    window.events.loaded += ready
    try:
        webview.start(debug=bool(os.environ.get("FILETOOL_DEBUG")))
    finally:
        server.shutdown()
        app.close()


def main() -> None:
    open_window(sys.argv[1:])


if __name__ == "__main__":
    main()
