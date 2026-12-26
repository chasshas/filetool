# 파일툴 (filetool)

**English:** a local, offline-first toolbox for Windows and macOS that converts and edits HWP (Korean word processor), PDF, Office, image, video, audio and archive files. One engine serves a desktop window, a command line (`ft`) and an MCP server for AI assistants. Original files are not overwritten. The interface and messages are in Korean.

```powershell
git clone https://github.com/chasshas/filetool.git
cd filetool
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

On macOS run `./setup.sh` instead (needs Python 3.12+ and Homebrew), then use `./ft`. Office conversion on macOS drives the installed Microsoft Office through AppleScript. There, PowerPoint files must be macro-free `.pptx`, and Excel asks once for access to `~/.filetool/office`.

On Windows it needs Python 3.12+ and winget. The setup script creates a virtual environment, downloads rhwp, and installs FFmpeg and 7-Zip if they are missing. Office conversion also needs Microsoft Office. To change per-PC settings, run `.\ft config init` and edit `%USERPROFILE%\.filetool\config.toml`.

---

한글·PDF·이미지·영상·오디오·압축 파일을 한곳에서 다루는 개인용 도구입니다.
화면(GUI), 명령줄(CLI), AI 연결(MCP)이 같은 엔진을 씁니다. 모든 처리는 이 PC 안에서만 하고, 원본은 덮어쓰지 않습니다.

## 설치

### macOS

Python 3.12 이상과 Homebrew가 필요합니다.

```bash
./setup.sh
```

화면은 `파일툴.command`를 두 번 누르고, 명령줄은 `./ft`를 씁니다. 아래 예시의 `.\ft`는 `./ft`로 바꿔 읽으세요. AI 연결은 `<이 폴더>/.venv/bin/python -m filetool mcp --allow ~/Documents`입니다.

처음 오피스 문서를 바꿀 때 macOS가 권한을 물으면 허용하세요. 거절했다면 시스템 설정 > 개인정보 보호 및 보안 > 자동화에서 켭니다. 영상의 그래픽 가속은 VideoToolbox를 씁니다.

**Excel 폴더 허용 (한 번만)**: Excel을 처음 변환할 때 `Grant File Access` 창이 뜹니다. **Select…**를 누르고 `Cmd+Shift+G`로 `~/.filetool/office`를 입력한 뒤, 이 `office` 폴더를 허용하세요. 이 폴더에는 변환 중인 문서의 임시 복사본만 잠깐 들어갑니다. 창을 그대로 두면 10분 뒤 변환이 실패합니다. `FILETOOL_HOME`을 바꿨다면 그 아래의 `office` 폴더를 허용합니다.

**PowerPoint 제한**: Mac의 PowerPoint는 매크로를 막는 설정이 되지 않아, 매크로가 없는 `.pptx`만 변환합니다. `.ppt`와 `.ppsx`는 `.pptx`로 저장한 뒤 변환하세요.

### Windows

Windows, Python 3.12 이상, winget이 필요합니다. `git clone`이나 ZIP으로 받은 뒤 PowerShell에서 이 폴더로 와서 실행합니다. 폴더를 다른 곳으로 옮긴 뒤에도 한 번 다시 실행하세요.

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

## 쓰는 법

**화면**: `파일툴.cmd`를 두 번 누르고 파일을 끌어다 놓습니다. 그 파일로 할 수 있는 일만 나옵니다.

**명령줄**: `ft <분야> <기능> 파일... [옵션]`

```
.\ft list                                                  모든 기능
.\ft pdf merge --help                                      기능 설명
.\ft pdf merge *.pdf -o 합본.pdf
.\ft hwp to-pdf 보고서.hwp
.\ft hwp fill 신청서.hwp --values 성명=홍길동 --values 부서=총무과
.\ft video cut 영상.mp4 --start 0:10 --end 1:20
.\ft video compress 영상.mp4 --target 25MB
.\ft image convert *.heic --format jpg -o 변환\
.\ft files rename *.jpg --template "여행_{n:03}"            미리보기
.\ft files rename *.jpg --template "여행_{n:03}" --apply    실제로 바꾸기
```

- `-o`를 빼면 원본 옆에 새 이름으로 저장합니다.
- `--json`을 붙이면 결과를 JSON으로 출력합니다. 하나라도 실패하면 종료 코드는 1입니다.
- 용량의 1MB는 100만 바이트로 계산합니다. 어떤 업로드 제한에도 넘치지 않게 하려는 것입니다.

**AI 연결(MCP)**: `--allow`(없으면 설정 파일의 `allow`)로 정한 폴더만 AI가 읽고 씁니다. 여러 번 쓸 수 있습니다.

```
claude mcp add filetool -- "<이 폴더>\.venv\Scripts\python.exe" -m filetool mcp --allow "C:\Users\<이름>\Documents"
```

Claude Desktop 등은 설정 파일에 이렇게 넣습니다.

```json
{ "mcpServers": { "filetool": {
  "command": "<이 폴더>\\.venv\\Scripts\\python.exe",
  "args": ["-m", "filetool", "mcp", "--allow", "C:\\Users\\<이름>\\Documents"]
} } }
```

한글 문서의 표 구조나 서식까지 AI로 세밀하게 고치려면 rhwp의 자체 MCP 서버도 함께 연결할 수 있습니다: `engines\rhwp\rhwp.exe mcp-serve`

## 설정

PC마다 다른 값은 `%USERPROFILE%\.filetool\config.toml` 하나에 적습니다. 파일이 없어도 자동으로 정해지므로 바꾸고 싶은 것만 적으면 됩니다.

```powershell
.\ft config init
```

```powershell
.\ft config
```

앞의 것은 설명이 달린 설정 파일을 만들고, 뒤의 것은 지금 적용되는 값을 보여 줍니다.

| 설정 | 환경 변수 | 뜻 |
|---|---|---|
| `allow` | (`ft mcp --allow`) | AI가 읽고 쓸 수 있는 폴더 |
| `webfonts` | `FILETOOL_WEBFONTS=1` | 없는 글꼴을 인터넷에서 받기 |
| `font_folders` | `RHWP_FONT_PATH` | 한글 문서용 글꼴 폴더 |
| `[tools]`의 `ffmpeg`, `ffprobe`, `rhwp`, `7z` | `FILETOOL_FFMPEG` 등 | 프로그램 위치 |
| | `FILETOOL_HOME` | 설정과 기록을 두는 폴더 (기본 `~/.filetool`) |

우선순위는 명령줄 옵션, 환경 변수, 설정 파일, 자동 찾기 순서입니다. `allow`를 적어 두면 아래 연결 명령에서 `--allow`를 뺄 수 있습니다.

## 알아둘 점

- **한글 → PDF**: 기본은 모양 우선입니다. 긴 문서는 `--mode fast`가 훨씬 빠르지만 굵은 글씨가 얇아질 수 있습니다.
- **글꼴**: 이 PC에 없는 글꼴은 비슷한 글꼴로 바꾸고 알려 줍니다. 인터넷에서 받아 오게 하려면 설정의 `webfonts = true`를 씁니다.
- **PDF → 한글**: 배치가 원본과 똑같지는 않습니다. 이어서 고칠 문서라면 `--layout editable`이 낫습니다.
- **오피스 → PDF**: 설치된 Microsoft Office를 뒤에서 실행합니다. 매크로는 막습니다(Mac의 PowerPoint는 막을 수 없어 매크로 없는 `.pptx`만 받습니다). 암호가 걸린 문서는 다루지 않습니다.
- **영상 빠른 자르기**: 다시 압축하지 않아 화질이 그대로지만 시작점이 조금 앞당겨질 수 있습니다.
- **ZIP 암호**: 영문·숫자·기호만 됩니다. 한글 암호는 7Z를 쓰세요.
- **이름 바꾸기**만 원본 파일의 이름을 직접 바꿉니다. `ft files undo-rename`으로 되돌립니다. 기록은 `~/.filetool`에 남습니다.

## 다음에 넣을 것 (2차)

- 한글: 메일머지, 문서 비교, HWP↔DOCX(설치된 한글 2020 이용), 화면 안에서 편집
- PDF: OCR, PDF→DOCX, 서명 넣기, 양식 채우기, 내용 가리기
- 오피스: Markdown↔DOCX, XLSX↔CSV
- 이미지: 배경 제거, 업스케일, 모자이크, 이어붙이기, OCR
- 영상·오디오: 자동 자막·받아쓰기, 자막 입히기, 배속, 소리 교체, 무음 구간 제거, 페이드, 태그 편집
- 파일: 중복 찾기, 폴더 감시 자동 처리, QR

## 구조

```
src/filetool/core/      기능 등록부, 실행기, 안전한 저장, 외부 프로그램 실행
src/filetool/ops/       분야별 기능. @operation으로 등록하면 CLI·GUI·MCP에 모두 나타난다
src/filetool/cli.py     명령줄
src/filetool/mcp_server.py  MCP 서버
src/filetool/gui/       창과 화면
tests/                  .venv\Scripts\python -m pytest -n 8 --dist loadgroup
```

## 쓰인 프로그램과 라이선스

| 이름 | 라이선스 | 쓰임 |
|---|---|---|
| [rhwp](https://github.com/edwardkim/rhwp) 0.9.3 | MIT | 한글 문서 |
| FFmpeg 9.1 (Gyan 빌드) | GPL-3.0 | 영상·오디오 |
| PyMuPDF | AGPL-3.0 | PDF |
| Pillow, pillow-heif | MIT-CMU, BSD-3 | 이미지 |
| 7-Zip | LGPL 등 | 7Z·RAR, 암호 압축 |
| MCP SDK, click, pywebview, pywin32 | MIT, BSD-3, BSD-3, PSF | 연결·명령줄·창 |

이 저장소의 코드는 [AGPL-3.0](LICENSE)입니다. 위 프로그램들은 저장소에 들어 있지 않고 설치할 때 각자 받으며, 각자의 라이선스를 따릅니다. 함께 묶어 배포하려면 PyMuPDF(AGPL)와 FFmpeg(GPL)의 조건을 확인하세요.
