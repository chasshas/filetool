# macOS 지원 설계 (승인: 2026-12-27)

## 목적
filetool을 Windows와 똑같이 Mac(Apple Silicon)에서도 쓰고, 이 Mac에 설치까지 마친다.

## 목표 / 비목표
- 목표: CLI·GUI·MCP와 모든 분야 기능이 macOS에서 동작. Windows 동작은 그대로.
- 비목표: 새 기능 추가, Linux 지원.
- 실패로 보는 것: 원본이나 기존 파일이 덮어써지는 것.

## 접근 (오피스 → PDF)
1. 설치된 MS Office를 AppleScript로 조작 — 모양이 원본과 같음 / 권한 허용 필요, 매크로 차단 확인 필요. **선택**
2. LibreOffice — 안정적 / 글꼴·배치 차이.
3. 미지원 — 작업 적음 / 기능 누락.

## 결정
- 덮어쓰기 방지: POSIX의 rename은 대상을 덮어쓰므로 원자적으로 실패하는 방식으로 바꾼다.
- `setup.sh`: venv, rhwp(macos, SHA-256 확인), Homebrew ffmpeg·sevenzip.
- 실행: `./ft`, `파일툴.command`.
- 파일 열기 `open`, 글꼴은 Apple SD Gothic Neo와 한컴오피스 번들 글꼴, 가속은 VideoToolbox.
- MCP: Claude Code 사용자 범위, 허용 폴더 `~/Documents`, `~/Downloads`.
- `mac-support` 브랜치로 PR. main에 직접 넣지 않는다. Windows 테스트는 이 환경에서 불가.

## 구현자 재량
모듈 배치, 테스트 구성, 매크로 차단을 보장 못 할 때의 처리(보장 못 하면 매크로 포함 문서는 거부).
