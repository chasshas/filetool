"""화면이 부르는 서버. 창 없이 실제 HTTP로 확인한다."""

import http.client
import json
import time
from urllib.parse import quote, urlsplit

import pytest

from filetool.gui.server import WEB, App, start


class Browser:
    def __init__(self, url):
        parts = urlsplit(url)
        self.host, self.query = parts.netloc, parts.query
        self.cookie = None
        status, headers, _ = self.request("GET", f"/?{self.query}")
        assert status == 303
        self.cookie = headers["Set-Cookie"].partition(";")[0]

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection(self.host, timeout=30)
        if self.cookie:
            headers.setdefault("Cookie", self.cookie)
        connection.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, dict(response.getheaders()), data

    def api(self, name, expect=200, **body):
        status, _, data = self.request("POST", f"/api/{name}", json.dumps(body), Content_Type="application/json")
        assert status == expect, data.decode()
        return json.loads(data)

    def finish(self, job_id):
        for _ in range(150):
            job = next(j for j in self.api("jobs")["jobs"] if j["id"] == job_id)
            if job["state"] not in ("waiting", "running"):
                return job
            time.sleep(0.1)
        raise AssertionError("작업이 끝나지 않았습니다")


@pytest.fixture
def browser():
    app = App()
    server, url = start(app)
    yield Browser(url)
    server.shutdown()
    app.close()
    assert not app.temp.exists()


def test_page_and_every_operation(browser):
    status, headers, page = browser.request("GET", "/")
    assert status == 200 and "파일툴" in page.decode() and "default-src 'none'" in headers["Content-Security-Policy"]
    for name in (p.name for p in WEB.iterdir()):
        assert browser.request("GET", f"/{name}")[0] == 200
    assert len(browser.api("catalog")["operations"]) > 50


def test_strangers_are_refused(browser, make_pdf):
    path = str(make_pdf())
    browser.api("add", paths=[path])
    good = {"Content_Type": "application/json"}
    assert browser.request("GET", "/", Cookie="")[0] == 403
    assert browser.request("GET", f"/media?path={quote(path)}", Cookie="ft=1")[0] == 403
    assert browser.request("GET", "/", Host="evil.example")[0] == 403
    assert browser.request("POST", "/api/jobs", "{}", Origin="http://evil.example", **good)[0] == 403
    assert browser.request("POST", "/api/jobs", "{}", Content_Type="text/plain")[0] == 403
    assert browser.request("GET", "/../server.py")[0] == 404


def test_only_listed_files_are_served(browser, make_pdf):
    src = make_pdf()
    assert browser.request("GET", f"/media?path={quote(str(src))}")[0] == 400
    browser.api("run", 400, op="pdf.rotate", inputs=[str(src)], params={})
    browser.api("add", paths=[f'"{src}"'])  # 탐색기의 '경로로 복사'는 따옴표가 붙는다
    status, headers, data = browser.request("GET", f"/media?path={quote(str(src))}", Range="bytes=0-3")
    assert (status, data, headers["Content-Range"]) == (206, b"%PDF", f"bytes 0-3/{src.stat().st_size}")
    assert browser.request("GET", f"/media?path={quote(str(src))}", Range="bytes=-6")[2].strip().endswith(b"EOF")
    assert browser.request("GET", f"/thumb?path={quote(str(src))}&page=2&side=100")[2].startswith(b"\x89PNG")
    assert "9쪽은 없습니다" in browser.request("GET", f"/thumb?path={quote(str(src))}&page=9")[2].decode()


def test_run_and_continue(browser, make_pdf, tmp_path):
    src, folder = make_pdf(), tmp_path / "저장할 곳"
    folder.mkdir()
    browser.api("add", paths=[str(src)])
    job = browser.finish(browser.api("run", op="pdf.rotate", inputs=[str(src)], params={"angle": "180"}, folder=str(folder))["id"])
    out = job["report"]["results"][0]["outputs"][0]
    assert job["state"] == "done" and (folder / "문서_회전.pdf").samefile(out)
    job = browser.finish(browser.api("run", op="pdf.split", inputs=[out], params={}, folder=str(folder))["id"])
    assert len(job["report"]["results"][0]["outputs"]) == 5


def test_rename_preview_never_renames(browser, make_pdf):
    src = make_pdf()
    browser.api("add", paths=[str(src)])
    data = browser.api("try", op="files.rename", inputs=[str(src)], params={"template": "새 이름", "apply": True})["data"]
    assert data["changes"] and src.exists()
    browser.api("try", 400, op="pdf.rotate", inputs=[str(src)])


def test_unplayable_video_gets_a_preview(browser, media, go, tmp_path):
    avi = go("video.convert", media["silent"], tmp_path / "a.avi").outputs[0]
    browser.api("add", paths=[str(avi)])
    status, headers, data = browser.request("GET", f"/proxy?path={quote(str(avi))}")
    assert status == 200 and headers["Content-Type"] == "video/mp4" and b"ftyp" in data[:16]


def test_failure_and_cancel(browser, media, tmp_path):
    browser.api("add", paths=[str(media["silent"]), str(media["video"])])
    job = browser.finish(browser.api("run", op="video.extract-audio", inputs=[str(media["silent"])], params={})["id"])
    assert job["state"] == "failed" and "소리가" in job["report"]["results"][0]["error"]
    running = browser.api("run", op="video.convert", inputs=[str(media["video"])], params={"codec": "av1"}, folder=str(tmp_path))["id"]
    browser.api("cancel", id=running)
    assert browser.finish(running)["state"] == "cancelled" and not list(tmp_path.iterdir())
