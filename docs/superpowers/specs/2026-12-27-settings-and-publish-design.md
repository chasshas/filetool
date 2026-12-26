# Settings file and public release (approved)

**Intent:** publish filetool on GitHub so others can use it; whatever differs between PCs is adjustable.

**Non-goals:** translating the UI, a settings screen in the window, non-Windows support.

**Approaches**
- Document the existing environment variables only: least work, awkward to set up.
- **Settings file (chosen):** one commented file, works for CLI, window and MCP.
- Settings screen in the window: friendliest, much more work.

**Design**
- `~/.filetool/config.toml` (folder movable with `FILETOOL_HOME`): `allow`, `webfonts`, `font_folders`, `[tools]` for `ffmpeg`, `ffprobe`, `rhwp`, `7z`.
- `ft config` shows the values in effect; `ft config init` writes a commented template and never overwrites.
- Priority: command-line options, environment variables, file, auto-detection.
- A mistyped key, bad TOML or a tool path that does not exist is an error naming the file.
- README gets an English introduction; license is AGPL-3.0 (PyMuPDF is AGPL).
- Repo: public `chasshas/filetool`, commits with the GitHub noreply address.
