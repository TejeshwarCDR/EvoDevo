<#
.SYNOPSIS
Create the pinned Python environment (.venv) on native Windows.

.DESCRIPTION
Installs the exact library versions of the registered lab environment
(scripts\win\requirements-windows.txt), PyTorch 2.14.0+cpu and the EvoGym 2.0.0
wheel into a new virtual environment, then prints the next commands.
The registered runs used CPython 3.10.20.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File scripts\setup\bootstrap.ps1
.venv\Scripts\python.exe scripts\setup\doctor.py
#>
param(
    [string]$Python = "py -3.10",
    [string]$Venv = ".venv",
    [switch]$Tools,
    [switch]$ToolsOnly
)
$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Exe $($Arguments -join ' ')" }
}

# A path to an interpreter may contain spaces; otherwise split "py -3.10" into launcher and arguments.
if (Test-Path -LiteralPath $Python -PathType Leaf) { $launcher = @($Python) } else { $launcher = $Python.Split(" ") }
$pyExe = $launcher[0]
$pyArgs = @($launcher | Select-Object -Skip 1)
$version = & $pyExe @pyArgs -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
if ($LASTEXITCODE -ne 0) { throw "Python not found. Install CPython 3.10 (3.10.20 recommended) or pass -Python." }
if (-not $version.StartsWith("3.10.")) { throw "Python $version found; Python 3.10 is required. Pass -Python." }
if ($version -ne "3.10.20") {
    Write-Warning "Python $version; the registered runs used 3.10.20. Pins install, but results may differ in the last digits."
}
function New-ToolsVenv {
    if (Test-Path ".tools-venv") { Write-Host ">> .tools-venv exists; leaving it unchanged"; return }
    Write-Host ">> creating .tools-venv with the pinned release tools"
    Invoke-Checked $pyExe ($pyArgs + @("-m", "venv", ".tools-venv"))
    Invoke-Checked ".tools-venv\Scripts\python.exe" @("-m", "pip", "install", "--no-cache-dir", "-r", "requirements-tools.txt")
}
if ($ToolsOnly) { New-ToolsVenv; Write-Host ">> done: .tools-venv is ready"; exit 0 }
if (Test-Path $Venv) { throw "$Venv already exists. Remove it, pass another -Venv, or pass -ToolsOnly for the release tools alone." }

Write-Host ">> creating $Venv with Python $version"
Invoke-Checked $pyExe ($pyArgs + @("-m", "venv", $Venv))
$py = Join-Path $Venv "Scripts\python.exe"
$pip = @("-m", "pip", "install", "--no-deps", "--no-cache-dir", "--disable-pip-version-check")

Write-Host ">> installing the pinned lab libraries"
Invoke-Checked $py ($pip + @("-r", "scripts\win\requirements-windows.txt"))
Write-Host ">> installing PyTorch"
Invoke-Checked $py ($pip + @("--index-url", "https://download.pytorch.org/whl/cpu", "torch==2.14.0+cpu"))
Write-Host ">> installing the EvoGym 2.0.0 wheel"
Invoke-Checked $py ($pip + @("--only-binary=:all:", "evogym==2.0.0"))

if ($Tools) { New-ToolsVenv }

Invoke-Checked $py @("-c", "import evogym.envs, gymnasium, stable_baselines3, torch; print('imports ok: torch', torch.__version__)")
Write-Host ">> done. Next (UTF-8 mode, as on the registered Windows platform):"
Write-Host '   $env:PYTHONUTF8 = "1"'
Write-Host "   $py scripts\setup\doctor.py"
Write-Host "   $py -m pytest"
