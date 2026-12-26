# 파일툴 설치: Python 환경, rhwp, FFmpeg, 7-Zip을 준비한다. 여러 번 실행해도 된다.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$rhwpVersion = '0.9.3'
$rhwpHash = '07054649E84507C05BD412FAC9C95A45B002B36C6403E2B5EFDB53DF30B9AE8C'

function Get-Tool($name) { Get-Command $name -ErrorAction SilentlyContinue }

Write-Host '1/4 Python 환경'
$python = "$root\.venv\Scripts\python.exe"
$works = (Test-Path $python) -and $(& $python -c 'import sys' 2>$null; $LASTEXITCODE -eq 0)
if (-not $works) {
    # 목록에는 있지만 실제로는 지워진 Python도 있어서, 하나씩 실행해 보고 되는 것을 고른다.
    $found = $null
    foreach ($try in @('python'), @('py', '-3.12'), @('py', '-3.13'), @('py', '-3.14'), @('py', '-3')) {
        if (-not (Get-Tool $try[0])) { continue }
        $rest = @($try | Select-Object -Skip 1)
        try { $path = & $try[0] @rest -c 'import sys; print(sys.executable if sys.version_info >= (3, 12) else str())' 2>$null } catch { $path = $null }
        if ($LASTEXITCODE -eq 0 -and $path) { $found = $path; break }
    }
    if (-not $found) { throw 'Python 3.12 이상이 필요합니다: winget install Python.Python.3.12' }
    # 폴더를 옮기면 가상환경이 깨지므로 새로 만든다.
    & $found -m venv --clear "$root\.venv"
    if ($LASTEXITCODE) { throw 'Python 환경을 만들지 못했습니다.' }
}
& $python -m pip install --quiet --disable-pip-version-check -e "$root[dev]"
if ($LASTEXITCODE) { throw 'Python 라이브러리를 설치하지 못했습니다.' }

Write-Host '2/4 rhwp'
$rhwp = "$root\engines\rhwp"
if (-not (Test-Path "$rhwp\rhwp.exe")) {
    $name = "rhwp-v$rhwpVersion-windows-x86_64.zip"
    $zip = Join-Path ([IO.Path]::GetTempPath()) $name
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest "https://github.com/edwardkim/rhwp/releases/download/v$rhwpVersion/$name" -OutFile $zip -UseBasicParsing
    if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $rhwpHash) { Remove-Item $zip; throw 'rhwp 파일이 공식 배포본과 다릅니다.' }
    New-Item -ItemType Directory -Force "$root\engines" | Out-Null
    Expand-Archive $zip "$root\engines" -Force
    Remove-Item $zip
}

Write-Host '3/4 FFmpeg'
if (-not (Get-Tool ffmpeg) -and -not (Test-Path "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*")) {
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
}

Write-Host '4/4 7-Zip'
if (-not (Get-Tool 7z) -and -not (Test-Path "$env:ProgramFiles\7-Zip\7z.exe")) {
    winget install --id 7zip.7zip -e --accept-source-agreements --accept-package-agreements
}

Write-Host ''
& $python -m filetool doctor
Write-Host ''
Write-Host '화면으로 쓰기: 파일툴.cmd를 두 번 누르세요.'
Write-Host 'Claude Code에 연결하기 (폴더는 원하는 곳으로 바꾸세요):'
Write-Host "  claude mcp add filetool -- `"$python`" -m filetool mcp --allow `"$env:USERPROFILE\Documents`""
