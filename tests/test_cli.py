import json
import subprocess
import sys
from pathlib import Path


def ft(*args, encoding="utf-8", **kw):
    env_encoding = {"PYTHONIOENCODING": encoding}
    import os

    cmd = [sys.executable, "-m", "filetool", *map(str, args)]
    return subprocess.run(cmd, capture_output=True, encoding=encoding, env={**os.environ, **env_encoding}, **kw)


def test_whole_command(make_pdf, tmp_path):
    make_pdf("p1.pdf", 1), make_pdf("p2.pdf", 1), make_pdf("p10.pdf", 1)
    done = ft("pdf", "merge", "p*.pdf", "-o", "합본.pdf", "--no-bookmarks", "--json", cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    report = json.loads(done.stdout)
    assert [Path(i).name for i in report["results"][0]["inputs"]] == ["p1.pdf", "p2.pdf", "p10.pdf"]
    assert (tmp_path / "합본.pdf").exists()
    info = json.loads(ft("info", "합본.pdf", "--json", cwd=tmp_path).stdout)
    assert info[0]["pages"] == 3


def test_json_survives_a_korean_console(make_pdf, tmp_path):
    done = ft("pdf", "rotate", make_pdf(), "--json", encoding="cp949")
    assert json.loads(done.stdout)["results"][0]["outputs"][0].endswith("문서_회전.pdf")


def test_errors_and_exit_codes(make_pdf, tmp_path):
    src = make_pdf()
    missing = ft("pdf", "rotate", tmp_path / "없음.pdf")
    assert missing.returncode == 1 and "파일이 없습니다" in missing.stderr and "Traceback" not in missing.stderr
    bad = ft("pdf", "delete", src, "--pages", "99")
    assert bad.returncode == 1 and "99쪽은 없습니다" in bad.stderr
    assert ft("mcp").returncode == 1


def test_field_values(tmp_path):
    from filetool.cli import _collect
    from filetool.core.registry import load_all

    op = load_all().get("hwp.fill")
    assert _collect(op, {"values": ("성명=홍길동", "식=a=b")}) == {"values": {"성명": "홍길동", "식": "a=b"}}
    assert op.parse_params(_collect(op, {"values": ('{"성명": "김"}',)}))["values"] == {"성명": "김"}


def test_help_for_everything():
    from click.testing import CliRunner

    from filetool.cli import main
    from filetool.core.registry import load_all

    for op in load_all().operations.values():
        result = CliRunner().invoke(main, [op.category, op.name, "--help"])
        assert result.exit_code == 0 and op.title in result.output, op.id
