param([switch]$Live, [switch]$ShowDesktop)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = 'python.exe' }
$options = @()
if ($Live) { $options += '--live' }
if ($ShowDesktop) { $options += '--show-desktop' }
& $python "$PSScriptRoot\verify.py" @options
exit $LASTEXITCODE
