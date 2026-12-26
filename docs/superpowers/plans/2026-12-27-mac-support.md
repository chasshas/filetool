# macOS 지원 구현 계획

> **For agentic workers:** superpowers:executing-plans로 순서대로 실행한다.

**Goal:** filetool을 이 Mac(Apple Silicon)에서 Windows와 같이 쓰고 설치까지 마친다.
**Spec:** ../specs/2026-12-27-mac-support-design.md

## Global Constraints
- Windows 동작은 바꾸지 않는다(`sys.platform` 분기). 원본·기존 파일은 덮어쓰지 않는다.
- 각 Task: 실패하는 테스트 → 구현 → `.venv/bin/python -m pytest -q -n 8 --dist loadgroup` → 커밋.

## Review Focus
- 같은 이름의 결과가 저장 직전에 생긴 경우 → 덮어쓰지 않고 다른 이름/오류.
- 맥에서 만든 NFD 한글 파일 이름을 ZIP에 담는 경우 → NFC로 저장.
- 암호·매크로가 있는 Office 문서 → 멈추지 않고 오류, 매크로 실행 안 됨.
- 변환 중 취소 → 우리가 연 문서만 닫고 사용자의 Office 창은 그대로.
- PATH가 짧은 GUI/MCP 환경 → Homebrew 도구를 찾는다.

### Task 1: 안전한 이름 바꾸기
`core/context.py`: `rename_exclusive(src: Path, dst: Path) -> None` (대상이 있으면 FileExistsError; darwin은 `renamex_np(RENAME_EXCL)`, 미지원 볼륨은 확인 후 rename). `_move`, `ops/files.py::_move_all`에서 사용. undo-rename 키는 NFC.
Test: 있는 파일·빈 폴더에 대해 FileExistsError이고 내용이 그대로.

### Task 2: 도구 찾기·압축·오디오
- `process.py::find_tool`: 7z는 `7zz`도, darwin은 `/opt/homebrew/bin`, `/usr/local/bin`도. 설치 안내는 brew.
- `files.py`: `st_file_attributes`는 있을 때만; ZIP에 넣는 이름은 NFC.
- `media.py::audio_args`: ogg에서 libvorbis가 없으면 libopus.
- 테스트의 `"\\"` 분리는 `Path(i).name`.

### Task 3: 화면·글꼴·가속
- `gui/server.py::open`: darwin은 `open`, `open -R`.
- `ops/pdf.py::_font`, `ops/image.py::_text_stamp`: Apple SD Gothic Neo. `ops/hwp.py::_font_env`: 한컴오피스 앱 번들 글꼴.
- `ops/video.py::_video_args`: darwin gpu는 `h264_videotoolbox`/`hevc_videotoolbox` `-q:v` 65/55/45.
- 설정 예시·도움말의 Windows 경로를 플랫폼별로.

### Task 4: 오피스 → PDF (AppleScript)
Create `ops/office_mac.py`: `convert(ctx: Context, src: Path, out: Path, kind: str) -> None` (`kind` = word|excel|powerpoint). `ops/office.py::to_pdf`가 darwin에서 호출.
- Office 그룹 컨테이너 안의 고유 임시 폴더에 복사해 변환하고 결과만 가져온다.
- `automation security`를 force disable로 설정한 뒤에만 연다(설정 실패 = 변환 실패), 끝나면 복원.
- 암호는 가짜 암호를 넘겨 창 대신 오류. CSV는 UTF-8(BOM)로 바꿔 연다. 600초 제한.
- 우리가 띄운 앱이고 다른 문서가 없을 때만 종료.
Test: rtf·csv(cp949)의 PDF에 한글이 있음, 취소 시 Cancelled.

### Task 5: 설치·문서·배포
`setup.sh`(venv, rhwp SHA-256 74604840…046f / x86_64 a6464e57…b675, brew ffmpeg·sevenzip), `ft`, `파일툴.command`, README, `.gitattributes`. 실행 후 `claude mcp add -s user`(허용: ~/Documents, ~/Downloads), 검증, 푸시, PR.
