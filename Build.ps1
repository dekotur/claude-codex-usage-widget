$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    python.exe -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m PyInstaller --noconfirm --clean --onedir --windowed --name LimitsWidget --version-file windows-version.txt --collect-data tzdata widget.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$description = (Get-Item -LiteralPath 'dist\LimitsWidget\LimitsWidget.exe').VersionInfo.FileDescription
if ($description -ne 'Usage Limits Widget') { throw 'The Windows app name is missing from the executable' }
Write-Output "PASS Windows app name: $description"
$licenses = New-Item -ItemType Directory -Force -Path 'dist\LimitsWidget\licenses'
Copy-Item -LiteralPath 'LICENSE', 'THIRD_PARTY_NOTICES.md' -Destination 'dist\LimitsWidget'
$pythonHome = & $python -c 'import sys; print(sys.base_prefix)'
Copy-Item -LiteralPath (Join-Path $pythonHome 'LICENSE.txt') -Destination (Join-Path $licenses 'python.txt')
Copy-Item -LiteralPath 'dist\LimitsWidget\_internal\_tk_data\license.terms' -Destination (Join-Path $licenses 'tcl-tk.txt')
foreach ($package in 'pyte', 'wcwidth', 'tzdata', 'pyinstaller') {
    $files = Get-Item -Path ".venv\Lib\site-packages\$package-*.dist-info" | Get-ChildItem -Recurse -File |
        Where-Object { $_.Name -match '^(LICENSE|COPYING)' }
    if (-not $files) { throw "The license of $package is missing" }
    $files | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $licenses "$package-$($_.BaseName).txt") }
}
& $python -m zipfile -c 'dist\LimitsWidget-x64.zip' 'dist\LimitsWidget'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output "SHA-256: $((Get-FileHash -LiteralPath 'dist\LimitsWidget-x64.zip').Hash)"
