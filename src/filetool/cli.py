"""명령줄: ft <분야> <기능> 파일... [옵션]"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import click

from filetool import __version__
from filetool.core import config
from filetool.core.errors import Cancelled, FtError
from filetool.core.registry import CATEGORIES, Operation, Param, load_all
from filetool.core.runner import Report, expand_inputs, run
from filetool.core.values import format_size


class Progress:
    """터미널에서만 진행률을 한 줄로 보여 준다."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled and sys.stderr.isatty()
        self.shown = ""

    def __call__(self, fraction: float, message: str) -> None:
        if not self.enabled:
            return
        filled = round(fraction * 24)
        line = f"[{'█' * filled}{'·' * (24 - filled)}] {fraction * 100:3.0f}% {message[:40]}"
        if line != self.shown:
            sys.stderr.write(f"\r\x1b[K{line}")
            sys.stderr.flush()
            self.shown = line

    def clear(self) -> None:
        if self.shown:
            sys.stderr.write("\r\x1b[K")
            sys.stderr.flush()


def _print_json(value) -> None:
    # 파이프의 글자 인코딩이 UTF-8이 아니면 한글이 깨지므로 \uXXXX로 내보낸다.
    ascii_only = not sys.stdout.isatty() and (sys.stdout.encoding or "").lower().replace("-", "") != "utf8"
    click.echo(json.dumps(value, ensure_ascii=ascii_only, indent=2))


def _option(param: Param) -> click.Option:
    name = f"--{param.cli_name}"
    help_text = param.label + (f": {param.help}" if param.help else "")
    default = param.default
    if param.kind == "bool":
        shown = "켬" if default else "끔"
        return click.Option([f"{name}/--no-{param.cli_name}", param.name], default=None, help=f"{help_text} [기본: {shown}]")
    if param.kind == "choice":
        help_text += " (" + ", ".join(f"{k}: {v}" for k, v in param.choices.items()) + ")"
    if param.kind == "map":
        return click.Option(
            [name, param.name], multiple=True, metavar="이름=값", help=f"{param.label}: 여러 번 쓸 수 있습니다. JSON도 됩니다"
        )
    if param.kind == "password":
        help_text += " ('-'를 쓰면 화면에 보이지 않게 입력)"
    if default not in (None, "") and not isinstance(default, tuple):
        help_text += f" [기본: {default}]"
    if param.required:
        help_text += " [필수]"
    return click.Option([name, param.name], default=None, metavar=param.kind.upper(), help=help_text)


def _collect(op: Operation, options: dict) -> dict:
    params = {}
    for param in op.params:
        value = options.get(param.name)
        if param.kind == "map":
            if not value:
                continue
            if len(value) == 1 and value[0].lstrip().startswith("{"):
                value = value[0]
            else:
                pairs = [v.partition("=") for v in value]
                if bad := [k for k, sep, _ in pairs if not sep]:
                    raise FtError(f"'이름=값' 형식이어야 합니다: {bad[0]}")
                value = {k: v for k, _, v in pairs}
        elif value is None:
            continue
        elif param.kind == "password" and value == "-":
            value = click.prompt(param.label, hide_input=True, err=True)
        params[param.name] = value
    return params


def _show(op: Operation, report: Report) -> None:
    for item in report.items:
        name = item.inputs[0].name + (f" 외 {len(item.inputs) - 1}개" if len(item.inputs) > 1 else "")
        if item.error is not None:
            click.secho(f"[실패] {name}: {item.error}", fg="red", err=True)
            continue
        if item.message:
            click.echo(f"{name}: {item.message}")
        if op.output != "data":
            for path in item.outputs[:20]:
                click.echo(f"→ {path} ({format_size(path.stat().st_size)})")
            if len(item.outputs) > 20:
                click.echo(f"  … 외 {len(item.outputs) - 20}개")
        else:
            _show_data(item.data)


def _show_data(data: dict) -> None:
    for change in data.get("changes", []):
        click.echo(f"  {change['from']} → {change['to']}")
    for found in data.get("matches", []):
        click.echo(f"  {found['page']}쪽: {found['text']}")
    for f in data.get("fields", []):
        extra = f" ×{f['count']}" if f["count"] > 1 else ""
        click.echo(f"  {f['name']}{extra}" + (f" = {f['value']}" if f["value"] else ""))


def _command(op: Operation) -> click.Command:
    def callback(files, output=None, overwrite=False, as_json=False, **options):
        cancel = threading.Event()
        progress = Progress(not as_json)
        result: list = []

        def work() -> None:
            try:
                result.append(
                    run(
                        op.id, expand_inputs(files), _collect(op, options), output=output, overwrite=overwrite,
                        cancel=cancel, on_progress=progress,
                    )
                )
            except BaseException as e:
                result.append(e)

        if any(options.get(p.name) == "-" for p in op.params if p.kind == "password"):
            work()  # 암호 입력은 주 스레드에서 받아야 한다
        else:
            worker = threading.Thread(target=work)
            worker.start()
            while worker.is_alive():
                try:
                    worker.join(0.2)
                except KeyboardInterrupt:
                    cancel.set()  # 임시 파일을 정리하고 끝낼 때까지 기다린다
        progress.clear()
        outcome = result[0]
        if isinstance(outcome, BaseException):
            raise outcome
        if as_json:
            _print_json(outcome.to_json())
        else:
            _show(op, outcome)
        if not outcome.ok:
            raise SystemExit(1)

    params: list[click.Parameter] = [click.Argument(["files"], nargs=-1, required=True, metavar="파일...")]
    params += [_option(p) for p in op.params]
    if op.output != "data":
        what = "저장할 폴더" if op.output == "folder" else "저장할 파일이나 폴더"
        params += [
            click.Option(["-o", "--output"], metavar="경로", help=f"{what}. 비우면 원본 옆에 새 이름으로 저장"),
            click.Option(["--overwrite"], is_flag=True, help="-o로 정한 파일이 이미 있으면 바꿔치기 (원본은 바꾸지 않음)"),
        ]
    params.append(click.Option(["--json", "as_json"], is_flag=True, help="결과를 JSON으로 출력"))
    accepts = f"\n\n받는 파일: {', '.join(op.accepts)}" if op.accepts else ""
    help_text = f"{op.title}: {op.summary}{accepts}"
    return click.Command(op.name, callback=callback, params=params, help=help_text, short_help=f"{op.title}: {op.summary}")


class Main(click.Group):
    def main(self, *args, **kw):
        # click이 Windows에서 *나 ~가 든 값을 멋대로 풀지 않게 한다. 파일 이름은 expand_inputs가 직접 푼다.
        return super().main(*args, **{"windows_expand_args": False} | kw)

    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except Cancelled as e:
            click.secho(str(e), err=True)
            raise SystemExit(130) from None
        except FtError as e:
            click.secho(f"오류: {e}", fg="red", err=True)
            raise SystemExit(1) from None


_SETTINGS = {"help_option_names": ["-h", "--help"], "max_content_width": 110}


@click.group(cls=Main, context_settings=_SETTINGS)
@click.version_option(__version__, prog_name="ft")
def main() -> None:
    """한글·PDF·이미지·영상·오디오·압축 파일을 다루는 도구.

    예: ft pdf merge a.pdf b.pdf -o 합본.pdf
    """
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")


@main.command("list")
@click.option("--json", "as_json", is_flag=True)
def list_operations(as_json: bool) -> None:
    """쓸 수 있는 기능을 모두 보여 줍니다."""
    registry = load_all()
    if as_json:
        _print_json([{"id": op.id, "title": op.title, "summary": op.summary} for op in registry.operations.values()])
        return
    for key, title in CATEGORIES.items():
        click.secho(f"\n{title}", bold=True)
        for op in registry.by_category(key):
            click.echo(f"  ft {key} {op.name:<16} {op.title}")


@main.command()
@click.argument("files", nargs=-1, required=True)
@click.option("--json", "as_json", is_flag=True)
def info(files, as_json: bool) -> None:
    """파일 정보를 보여 줍니다 (쪽수, 크기, 길이, 코덱 등)."""
    from filetool.core.inspect import file_info

    results = []
    for name in expand_inputs(files):
        path = Path(name).resolve()
        if not path.is_file():
            raise FtError(f"파일이 없습니다: {name}")
        results.append(file_info(path))
    if as_json:
        _print_json(results)
        return
    for item in results:
        click.secho(item.pop("name"), bold=True)
        item["size"] = format_size(item["size"])
        for key, value in item.items():
            click.echo(f"  {key}: {value}")


@main.command()
def doctor() -> None:
    """필요한 프로그램이 설치되어 있는지 확인합니다."""
    from filetool.core.inspect import engine_status

    for name, status in engine_status().items():
        ok = not status.startswith("없음:")
        click.secho(f"[{'정상' if ok else '없음'}] {name}: {status}", fg="green" if ok else "red")


@main.command()
@click.option("--browser", is_flag=True, help="창 대신 주소를 출력합니다 (개발용)")
@click.argument("files", nargs=-1)
def gui(browser: bool, files) -> None:
    """화면으로 쓰는 프로그램을 엽니다."""
    from filetool.gui.app import open_window, serve_only

    if browser:
        serve_only(files)
    else:
        open_window(files)


@main.command()
@click.option("--allow", multiple=True, type=click.Path(path_type=Path), help="AI가 접근할 수 있는 폴더 (여러 번 지정)")
@click.option("--allow-all", is_flag=True, help="모든 위치를 허용")
def mcp(allow, allow_all: bool) -> None:
    """AI가 쓸 수 있는 MCP 서버를 실행합니다."""
    from filetool.mcp_server import serve

    roots = [] if allow_all else list(allow) or config.load().allow
    if not roots and not allow_all:
        raise FtError(
            "AI가 접근할 폴더를 --allow나 설정 파일(ft config init)로 정해 주세요. "
            "예: ft mcp --allow " + ("C:\\Users\\나\\Documents" if sys.platform == "win32" else "~/Documents")
        )
    serve(roots)


@main.group("config", invoke_without_command=True)
@click.pass_context
def config_command(ctx: click.Context) -> None:
    """PC마다 다른 설정을 보거나 만듭니다."""
    if ctx.invoked_subcommand:
        return
    settings, file = config.load(), config.path()
    click.echo(f"설정 파일: {file}" + ("" if file.is_file() else " (없음, ft config init으로 만들기)"))
    click.echo(f"AI가 접근할 폴더: {', '.join(map(str, settings.allow)) or '(ft mcp --allow로 지정)'}")
    click.echo(f"글꼴 폴더: {', '.join(map(str, settings.font_folders)) or '(자동)'}")
    click.echo(f"웹 글꼴: {'켬' if settings.webfonts else '끔'}")
    for name in config.TOOLS:
        click.echo(f"{name}: {settings.tools.get(name, '(자동)')}")
    for name, value in sorted(os.environ.items()):
        if name.upper().startswith("FILETOOL_") or name.upper() == "RHWP_FONT_PATH":
            click.echo(f"환경 변수(설정 파일보다 우선) {name}={value}")


@config_command.command("init")
def config_init() -> None:
    """설명이 달린 설정 파일을 만듭니다."""
    click.echo(f"만들었습니다: {config.write_template()}")


def _build() -> None:
    registry = load_all()
    for key, title in CATEGORIES.items():
        group = click.Group(key, help=f"{title} 기능", context_settings=_SETTINGS)
        for op in registry.by_category(key):
            group.add_command(_command(op))
        main.add_command(group)


_build()
