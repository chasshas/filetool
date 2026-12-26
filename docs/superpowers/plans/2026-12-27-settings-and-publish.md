# Settings file and public release Implementation Plan

> Executed in one session (superpowers:executing-plans).

**Goal:** one settings file for per-PC values, then a public GitHub repo.
**Spec:** `docs/superpowers/specs/2026-12-27-settings-and-publish-design.md`
**Constraints:** Windows, Python 3.12+, no new dependencies, UI text in Korean.
**Review focus:** Windows paths in TOML; `~` in paths; file saved with a BOM by Notepad; mistyped keys; a user's own settings leaking into tests.

### Task 1: `core/config.py`, its callers, `ft config`
- Test `tests/test_config.py`; isolate `FILETOOL_HOME` in `tests/conftest.py`.
- Produces `home() -> Path`, `path() -> Path`, `load() -> Settings(allow, webfonts, font_folders, tools)`, `write_template() -> Path`.
- Callers: `core/process.py:find_tool`, `ops/hwp.py:_font_env`, `ops/files.py:STATE`, `cli.py` (`mcp`, `config`).

### Task 2: sharing files
- `LICENSE` (AGPL-3.0, copied from the installed PyMuPDF), `pyproject.toml` license, `README.md` English intro and settings section, `.gitignore`, `.gitattributes` (`*.cmd` CRLF).

### Task 3: verify and publish
- Full tests here and from a fresh clone, scan for private data, `gh repo create chasshas/filetool --public --source . --push`.
