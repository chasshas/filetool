"""실제로 서버 프로세스를 띄우고 MCP로 통신한다."""

import base64
import json
import sys

import anyio
import pytest
from mcp import Client, StdioServerParameters, stdio_client

from filetool.core.registry import CATEGORIES


@pytest.fixture
def session(tmp_path):
    def call(script):
        async def main():
            params = StdioServerParameters(command=sys.executable, args=["-m", "filetool", "mcp", "--allow", str(tmp_path)])
            async with Client(stdio_client(params)) as client:
                await script(client)

        with anyio.from_thread.start_blocking_portal() as portal:
            portal.call(main)

    return call


def body(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def test_tools_and_a_whole_task(session, make_pdf, media, tmp_path):
    a, b = make_pdf("가.pdf", 2), make_pdf("나.pdf", 1)

    async def script(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {*CATEGORIES, "file_info", "list_files", "read_text", "preview", "job"}
        assert "[merge]" in tools["pdf"].description and "merge" in json.dumps(tools["pdf"].input_schema)

        listed = body(await client.call_tool("list_files", {"folder": str(tmp_path), "pattern": "*.pdf"}))
        assert len(listed["files"]) == 2
        merged = body(await client.call_tool("pdf", {"operation": "merge", "inputs": [str(a), str(b)]}))
        out = merged["results"][0]["outputs"][0]
        assert merged["status"] == "done" and body(await client.call_tool("file_info", {"path": out}))["pages"] == 3
        text = body(await client.call_tool("read_text", {"path": out, "first_page": 3}))
        assert "나-P1" in text["pages"][0]["text"] and text["next_page"] is None

        image = (await client.call_tool("preview", {"path": out, "max_side": 300})).content[0]
        assert image.mime_type == "image/png" and base64.b64decode(image.data).startswith(b"\x89PNG")

        plan = body(await client.call_tool("files", {"operation": "rename", "inputs": [str(a)], "options": {"template": "새 이름"}}))
        assert plan["results"][0]["data"]["applied"] is False and a.exists()

    session(script)


def test_errors_are_readable_and_folder_is_enforced(session, make_pdf, media):
    src = make_pdf()

    async def script(client):
        async def error(tool, **args):
            result = await client.call_tool(tool, args)
            assert result.is_error
            return result.content[0].text

        assert "허용하지 않은" in await error("file_info", path=str(media["video"]))
        assert "허용하지 않은" in await error("video", operation="mute", inputs=[str(media["video"])])
        assert "허용하지 않은" in await error("list_files", folder="C:/")
        assert "허용하지 않은" in await error("pdf", operation="rotate", inputs=[str(src)], output="C:/x.pdf")
        assert "없는 옵션" in await error("pdf", operation="rotate", inputs=[str(src)], options={"angel": 90})
        assert "없는 작업" in await error("job", job_id="999")

    session(script)


def test_long_jobs_return_a_number_and_can_be_cancelled(media, tmp_path, monkeypatch):
    from filetool import mcp_server

    monkeypatch.setattr(mcp_server, "_WAIT", 0.3)
    server, jobs = mcp_server.build([])

    async def main():
        async with Client(server) as client:
            args = {"operation": "convert", "inputs": [str(media["video"])], "output": str(tmp_path / "a.webm")}
            started = body(await client.call_tool("video", args))
            assert started["status"] == "running"
            stopped = body(await client.call_tool("job", {"job_id": started["job_id"], "cancel": True}))
            assert stopped["status"] in ("cancelled", "running")
            jobs.get(started["job_id"]).finished.wait(5)
            assert body(await client.call_tool("job", {"job_id": started["job_id"]}))["status"] == "cancelled"

    anyio.run(main)
    assert not list(tmp_path.iterdir())
