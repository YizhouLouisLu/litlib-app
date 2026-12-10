param([string]$OutputDirectory = "dist\windows")
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Split-Path $PSScriptRoot -Parent)
if ($env:OS -ne 'Windows_NT' -or [Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') { throw 'Run this build on Windows x64.' }
$root = (Get-Location).Path
New-Item -ItemType Directory -Force $OutputDirectory | Out-Null
$out = (Resolve-Path $OutputDirectory).Path
$stage = Join-Path $root ('build\windows-' + [guid]::NewGuid())
New-Item -ItemType Directory -Force $stage | Out-Null
try {
    $static = Join-Path $stage 'static'
    New-Item -ItemType Directory -Force $static, (Join-Path $static 'data'), (Join-Path $static 'mathjax') | Out-Null
    Copy-Item server/static/board.html, server/static/index.html, server/static/feed.js, server/static/feed.css, server/static/agent.js, server/static/agent.css $static
    Copy-Item server/static/mathjax/LICENSE, server/static/mathjax/tex-svg-full.js (Join-Path $static 'mathjax')
    Copy-Item server/static/reader.html, server/static/reader.js, server/static/reader.css, server/static/graph.js, server/static/undo.js, server/static/cmdk.js $static
    Copy-Item -Recurse server/static/pdfjs $static
    [IO.File]::WriteAllText((Join-Path $static 'data/equations.json'), "[]`n")
    python -m venv (Join-Path $stage 'venv')
    $py = Join-Path $stage 'venv/Scripts/python.exe'
    & $py -m pip install --disable-pip-version-check 'pyinstaller==6.22.3'
    & $py -m PyInstaller --noconfirm --clean --onedir --console --name litlib-server --distpath (Join-Path $stage 'pyout') --workpath (Join-Path $stage 'work') --specpath $stage --add-data "${static}:static" --hidden-import litlib_ai --hidden-import litlib_feed --hidden-import litlib_agent --paths server server/server.py
    $bundle = Join-Path $stage 'LitLib'
    dotnet publish windows/LitLib.csproj --configuration Release --self-contained true -r win-x64 -o $bundle
    Move-Item (Join-Path $stage 'pyout/litlib-server') (Join-Path $bundle 'backend')
    Copy-Item AGENTS.md, (Join-Path $PSScriptRoot 'README.md') $bundle
    python tests/portable.py (Join-Path $bundle 'backend/litlib-server.exe')
    $version = ([xml](Get-Content windows/LitLib.csproj -Raw)).Project.PropertyGroup.Version
    $zip = Join-Path $out "litlib-$version-windows-x64.zip"
    Compress-Archive -Path $bundle -DestinationPath $zip -Force
    Get-FileHash -Algorithm SHA256 $zip | Format-List
} finally {
    Remove-Item $stage -Recurse -Force
}
