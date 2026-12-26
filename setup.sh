#!/bin/bash
# 파일툴 설치(macOS): Python 환경, rhwp, FFmpeg, 7-Zip을 준비한다. 여러 번 실행해도 된다.
set -euo pipefail
cd "$(dirname "$0")"
root=$PWD
version=0.9.3
case "$(uname -m)" in
    arm64) arch=aarch64 hash=74604840d56a14f817e10f1728c8cf6f61ca4b418e07e3fedd967e9b0bfb046f ;;
    x86_64) arch=x86_64 hash=a6464e576b2040b8b0cc571c6b39e1fae15754c7d21125b162a5d8f53e22b675 ;;
    *) echo "지원하지 않는 Mac입니다." >&2; exit 1 ;;
esac

echo '1/4 Python 환경'
python="$root/.venv/bin/python"
if ! "$python" -c 'import sys' 2>/dev/null; then
    found=
    for try in python3.12 python3.13 python3.14 python3; do
        if "$try" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then found=$try; break; fi
    done
    [ -n "$found" ] || { echo 'Python 3.12 이상이 필요합니다: brew install python' >&2; exit 1; }
    "$found" -m venv --clear "$root/.venv"
fi
"$python" -m pip install --quiet --disable-pip-version-check -e "$root[dev]"

echo '2/4 rhwp'
if [ ! -x engines/rhwp/rhwp ]; then
    name="rhwp-v$version-macos-$arch.tar.gz"
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    curl -fsSL -o "$tmp/$name" "https://github.com/edwardkim/rhwp/releases/download/v$version/$name"
    echo "$hash  $tmp/$name" | shasum -a 256 -c - >/dev/null || { echo 'rhwp 파일이 공식 배포본과 다릅니다.' >&2; exit 1; }
    mkdir -p engines
    tar -xzf "$tmp/$name" -C engines
fi

need() { # 명령 이름, Homebrew 이름
    command -v "$1" >/dev/null || [ -x "/opt/homebrew/bin/$1" ] || [ -x "/usr/local/bin/$1" ] && return
    command -v brew >/dev/null || { echo "Homebrew가 필요합니다(https://brew.sh): $2" >&2; exit 1; }
    brew install "$2"
}
echo '3/4 FFmpeg'
need ffmpeg ffmpeg
echo '4/4 7-Zip'
need 7zz sevenzip

echo
"$python" -m filetool doctor
echo
echo '화면으로 쓰기: 파일툴.command를 두 번 누르세요.'
echo 'Claude Code에 연결하기 (폴더는 원하는 곳으로 바꾸세요):'
echo "  claude mcp add -s user filetool -- \"$python\" -m filetool mcp --allow \"$HOME/Documents\""
