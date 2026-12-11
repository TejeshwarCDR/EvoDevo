<#
.SYNOPSIS
  F7: one-time EvoDevo setup of a Windows run machine (msi, acer, lenovo).

.DESCRIPTION
  Run once per laptop, by its owner, from a normal (not "Run as administrator")
  Windows PowerShell window in the repository:

      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\win\install.ps1

  It asks for administrator rights exactly once (one UAC prompt), for the
  parts that need them. Running it again is safe: every step checks first and
  does only what is missing (idempotent).

  1. Prerequisites. Git (with core.autocrlf false and core.longpaths true),
     Visual Studio 2022 Build Tools with the C++ workload, CMake and uv. For
     anything missing it prints the exact command (winget, git config) and
     stops before changing anything.
  2. Python and libraries. .venv with uv's Python 3.10.20; torch 2.14.0+cpu
     from the PyTorch CPU index, then scripts\win\requirements-windows.txt
     (the lab's exact versions) with --no-deps; external\evogym cloned at
     f63c649c with its three simulator submodules and built into a wheel as in
     docs\campaign_prep\a3\WINDOWS_SETUP.md section 4; the smoke test; then
     `pip list --format=freeze` is compared with the manifest
     (scripts\win\evodevo_actions.py check-env) and the setup stops on any
     difference.
  3. Scheduled tasks. "EvoDevo autoresume" (this user, at logon and every 30
     minutes: scripts\win\evodevo_actions.py autoresume, windowless, logging to
     results\a3\logs\_machine\autoresume.log) and, elevated, "EvoDevo sensors"
     (SYSTEM, highest privileges, restarted on failure). The sensors task has no
     trigger: a launch, a relaunch and resume-after-oa start it, stop-oa ends it,
     so it never comes back by itself after a restart before an OA. It runs a
     copy of evodevo_sensors.ps1 under %ProgramData%\EvoDevo (checked against
     a pinned sha256), never the file in this user-writable repository, and
     %ProgramData%\EvoDevo is writable only by Administrators and SYSTEM (F8b).
     This user may run and end the sensors task, not change it.
     F10: "EvoDevo backup" (this user, every day at 19:00, or at the next start
     when the laptop was off: scripts\win\evodevo_actions.py backup under
     pythonw.exe, windowless) copies the results to campaign.local.yaml
     backup_dir with robocopy and never deletes anything (scripts\win\backup.ps1
     runs the same backup by hand).
  4. LibreHardwareMonitorLib 0.9.6 downloaded to %ProgramData%\EvoDevo and
     checked against the pinned sha256 (zip and DLL); the PawnIO 2.1.0 driver
     installer is downloaded, checked and started (its own window) only when
     PawnIO is not installed yet.
  5. Power. The active power plan's "maximum processor state" on AC is set to
     99 % (which turns turbo boost off); the old value is saved in
     %ProgramData%\EvoDevo\install_state.json and restored by -Uninstall.
     Sleep, lid and Windows Update settings are NOT changed (TEAM_GUIDE.md).
  6. Desktop shortcuts: EvoDevo Status, EvoDevo Freeze, EvoDevo Resume,
     EvoDevo Light mode, EvoDevo Stop for OA or shutdown, EvoDevo Resume after OA,
     EvoDevo Backup now (each runs scripts\win\evodevo_button.ps1).

  -Uninstall removes the three tasks and the seven shortcuts and restores the saved
  power setting (one UAC prompt). It leaves the repository, .venv, results,
  the downloaded files and the PawnIO driver alone, and it never stops a
  campaign (use "EvoDevo Stop for OA or shutdown" first).

  -SkipBuild skips step 2 (re-create tasks, shortcuts and the power setting only).
  -DryRun prints every action and changes nothing (no UAC prompt).

  -NoAdmin (3.2a, lab2: an account without administrator rights) never asks for
  them: no Build Tools or CMake check, no EvoGym build (it installs the PyPI
  evogym 2.0.0 cp310 win_amd64 wheel, sha256-pinned, whose non-compiled files are
  those of f63c649c), no sensors task, LibreHardwareMonitor or PawnIO (set
  heat_fallback: alert_only), no power-plan cap and no UAC step. (This script
  changes no Defender setting in any mode.) It registers only the two tasks of
  the current user and stops if Windows refuses them.
  -EnvScript FILE (3.2a: a machine whose PATH lives in a temporary profile): the
  tasks and shortcuts run "powershell -NoProfile -ExecutionPolicy Bypass" and
  dot-source FILE (absolute path) before Python, so they work with only the
  machine PATH. lab2:
      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\win\install.ps1 -NoAdmin -EnvScript C:\evodevo\env.ps1
  -Simulate FILE is the test hook (pwsh on any OS): native commands, downloads,
  shortcuts and elevation are recorded instead of run, with answers from FILE.

  Everything is ASCII and Windows PowerShell 5.1 compatible.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [switch]$Uninstall,
    [switch]$SkipBuild,
    [switch]$DryRun,
    [switch]$NoAdmin,
    [string]$EnvScript = "",
    [string]$Simulate = "",
    # Internal: the one elevated step, started by this script through UAC.
    [switch]$ElevatedPart,
    [string]$RepoRoot = "",
    [string]$UserSid = "",
    [string]$UserName = "",
    [string]$ResultFile = "",
    [switch]$RegisterUserTask
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

# --- pins (R10; WINDOWS_SETUP.md sections 3, 4 and 9) ----------------------------------------------
$PythonVersion = "3.10.20"
$TorchPin = "torch==2.14.0+cpu"
$TorchIndex = "https://download.pytorch.org/whl/cpu"
$EvoGymUrl = "https://github.com/EvolutionGym/evogym.git"
$EvoGymCommit = "f63c649c688adda1accad5f86731aad96606388a"
# 3.2a (-NoAdmin): the PyPI wheel, checked by pip against this sha256 (LAB2-W1 compared its files with f63c649c).
$EvoGymWheelPin = "evogym==2.0.0"
$EvoGymWheelSha256 = "e2c27e78f2bf90c151b8a7737d2ddfda6fbded74ac799fa8e4c84f7d51764c63"
$EvoGymSubmodules = @(
    @{ Path = "evogym/simulator/externals/pybind11"; Commit = "bcb6d63c" },
    @{ Path = "evogym/simulator/externals/glfw"; Commit = "df8d7bc8" },
    @{ Path = "evogym/simulator/externals/glew"; Commit = "7c2b7514" }
)
$LhmUrl = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip"
$LhmZipSha256 = "086d9f1b5a99e643edc2cfaaac16051685b551e4c5ac0b32a57c58c0e529c001"
$LhmDllSha256 = "6ebc194316536ba61af5be24508ad9fcbb2ecc685e716c12e787c79530f66bf0"
$PawnIoUrl = "https://github.com/namazso/PawnIO.Setup/releases/download/2.1.0/PawnIO_setup.exe"
$PawnIoSha256 = "a3a46226c5e2824f4cdd42be0eecbabfc672c86f7889710f5ab1e6ad385b47a0"
$MaxProcessorStateAc = 99
# F8b (B3): the sensors task (SYSTEM) runs a protected copy of this file; the copy must have this sha256.
$SensorsScriptSha256 = "cbb66308a87e50dd42b2ef430f1d91171a81c5819d90745ff1a34fbc4be6d755"
$AutoresumeTask = "EvoDevo autoresume"
$SensorsTask = "EvoDevo sensors"
$BackupTask = "EvoDevo backup"
$BackupAt = "19:00"
$Shortcuts = [ordered]@{
    "EvoDevo Status"                  = "status"
    "EvoDevo Freeze"                  = "freeze"
    "EvoDevo Resume"                  = "resume"
    "EvoDevo Light mode"              = "light"
    "EvoDevo Stop for OA or shutdown" = "stop-oa"
    "EvoDevo Resume after OA"         = "resume-after-oa"
    "EvoDevo Backup now"              = "backup"
}
$Winget = [ordered]@{
    "git"   = 'winget install --id Git.Git -e'
    "vs"    = 'winget install --id Microsoft.VisualStudio.2022.BuildTools -e --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"'
    "cmake" = 'winget install --id Kitware.CMake -e'
    "uv"    = 'winget install --id astral-sh.uv -e'
}

# --- simulation (tests) ----------------------------------------------------------------------------
$Sim = $null
if ($Simulate) {
    $Sim = Get-Content -LiteralPath $Simulate -Raw | ConvertFrom-Json
}
$Recording = [bool]($Sim -or $DryRun)
# Checks of results apply for real and under -Simulate (the answers are the truth); only -DryRun skips them.
$Checking = (-not $DryRun) -or [bool]$Sim
$script:AnswerUse = @{}

function Has-Prop($Object, [string]$Name) {
    if ($null -eq $Object) { return $false }
    return [bool]($Object.PSObject.Properties[$Name])
}

function Sim-Value([string]$Name, $Default) {
    if ($Sim -and (Has-Prop $Sim $Name)) { return $Sim.$Name }
    return $Default
}

if ($Sim) {
    # Test hook only (-Simulate): a simulated download cannot carry the real pinned bytes, so a test may
    # give its own hashes. The real pins above are checked against WINDOWS_SETUP.md by the tests.
    $LhmZipSha256 = [string](Sim-Value "lhm_zip_sha256" $LhmZipSha256)
    $LhmDllSha256 = [string](Sim-Value "lhm_dll_sha256" $LhmDllSha256)
    $PawnIoSha256 = [string](Sim-Value "pawnio_sha256" $PawnIoSha256)
}

function Record([string]$Kind, [string]$Text) {
    $line = "[$Kind] $Text"
    if ($Sim -and (Has-Prop $Sim "log")) {
        Add-Content -LiteralPath $Sim.log -Value $line -Encoding ASCII
    }
    if ($DryRun) { Write-Host "  (dry run) $line" -ForegroundColor DarkGray }
}

# --- output ----------------------------------------------------------------------------------------
$script:Problems = New-Object System.Collections.ArrayList
function Step([string]$Text) { Write-Host ""; Write-Host "== $Text" -ForegroundColor Cyan }
function Ok([string]$Text) { Write-Host "  OK   $Text" -ForegroundColor Green }
function Info([string]$Text) { Write-Host "  ..   $Text" }
function Warn([string]$Text) { Write-Host "  WARN $Text" -ForegroundColor Yellow }
function Missing([string]$Text, [string]$Fix) {
    Write-Host "  MISSING $Text" -ForegroundColor Red
    if ($Fix) { Write-Host "          fix: $Fix" -ForegroundColor Red }
    [void]$script:Problems.Add("$Text :: $Fix")
}
# Top level (not inside Die): the elevated step calls it after a success and from its own catch block.
function Write-ElevatedResult($Value) {
    if (-not $ResultFile) { return }
    $stream = [IO.File]::Open($ResultFile, [IO.FileMode]::CreateNew)
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes(($Value | ConvertTo-Json -Depth 4))
        $stream.Write($bytes, 0, $bytes.Length)
    } finally {
        $stream.Dispose()
    }
}

function Die([string]$Text) {
    if ($ElevatedPart) { throw $Text }  # reported back to the owner's window through -ResultFile
    Write-Host ""
    Write-Host "SETUP STOPPED: $Text" -ForegroundColor Red
    exit 1
}

# --- native commands, files and downloads (recorded under -Simulate / -DryRun) -----------------------
function Invoke-Native {
    param([string]$Exe, [string[]]$ArgList = @(), [switch]$Changes, [switch]$AllowFail, [string]$Cwd = "")
    $text = ($Exe + " " + ($ArgList -join " ")).Trim()
    if ($Sim) {
        Record "run" $text
        $index = 0
        foreach ($answer in @(Sim-Value "answers" @())) {
            $index += 1
            if ($text -match $answer.match) {
                if (Has-Prop $answer "seq") {
                    # Successive answers for the same command (e.g. check-env FAIL, then PASS).
                    $used = 0
                    if ($script:AnswerUse.ContainsKey($index)) { $used = $script:AnswerUse[$index] }
                    $script:AnswerUse[$index] = $used + 1
                    $steps = @($answer.seq)
                    $pick = $steps[[Math]::Min($used, $steps.Count - 1)]
                    $out = ""
                    if (Has-Prop $pick "out") { $out = [string]$pick.out }
                    return @{ Code = [int]$pick.code; Out = $out }
                }
                $code = 0
                if (Has-Prop $answer "code") { $code = [int]$answer.code }
                $out = ""
                if (Has-Prop $answer "out") { $out = [string]$answer.out }
                return @{ Code = $code; Out = $out }
            }
        }
        return @{ Code = 0; Out = "" }
    }
    if ($DryRun -and $Changes) {
        Record "run" $text
        return @{ Code = 0; Out = "" }
    }
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if ($Cwd) { Push-Location -LiteralPath $Cwd }
        try {
            $out = & $Exe @ArgList 2>&1 | ForEach-Object { "$_" }
            $code = $LASTEXITCODE
        } finally {
            if ($Cwd) { Pop-Location }
        }
    } catch {
        $out = @("$_")
        $code = 9009
    } finally {
        $ErrorActionPreference = $old
    }
    if ($null -eq $code) { $code = 0 }
    $joined = ($out -join "`n")
    if ($code -ne 0 -and -not $AllowFail) {
        Die "'$text' failed (exit $code):`n$joined"
    }
    return @{ Code = $code; Out = $joined }
}

function Test-Tool([string]$Name) {
    if ($Sim) {
        $present = @(Sim-Value "tools" @())
        return ($present -contains $Name)
    }
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

function Get-Download([string]$Url, [string]$Destination) {
    if ($Sim) {
        Record "download" "$Url -> $Destination"
        $map = Sim-Value "downloads" $null
        if ($map -and (Has-Prop $map $Url)) {
            Copy-Item -LiteralPath $map.$Url -Destination $Destination -Force
        } else {
            Set-Content -LiteralPath $Destination -Value "not the pinned file" -Encoding ASCII
        }
        return
    }
    if ($DryRun) { Record "download" "$Url -> $Destination"; return }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
}

function Get-Sha256([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return "" }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Write-File([string]$Path, [string]$Text, [string]$Encoding = "utf8") {
    if ($DryRun -and -not $Sim) { Record "write" $Path; return }
    $dir = Split-Path -Parent $Path
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    if ($Encoding -eq "unicode") {
        [System.IO.File]::WriteAllText($Path, $Text, [System.Text.Encoding]::Unicode)
    } else {
        [System.IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding($false)))
    }
}

function Ensure-Dir([string]$Path) {
    if (Test-Path -LiteralPath $Path) { return }
    if ($DryRun -and -not $Sim) { Record "mkdir" $Path; return }
    New-Item -ItemType Directory -Force -Path $Path | Out-Null
}

function Xml-Escape([string]$Text) { return [System.Security.SecurityElement]::Escape($Text) }

function Read-State([string]$Path) {
    if (Test-Path -LiteralPath $Path) {
        try { return (Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json) } catch { }
    }
    return New-Object PSObject
}

function Set-StateValue($State, [string]$Name, $Value) {
    if (Has-Prop $State $Name) { $State.$Name = $Value }
    else { $State | Add-Member -NotePropertyName $Name -NotePropertyValue $Value }
}

# --- locations -------------------------------------------------------------------------------------
if (-not $RepoRoot) { $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path }
$ProgramDataDir = Sim-Value "programdata" $env:ProgramData
if (-not $ProgramDataDir) { $ProgramDataDir = "C:\ProgramData" }
$EvoDir = Join-Path $ProgramDataDir "EvoDevo"
$StatePath = Join-Path $EvoDir "install_state.json"
$PayloadDir = Join-Path $EvoDir ("payload-" + [Guid]::NewGuid().ToString("N"))
$LhmDir = Join-Path $PayloadDir "LibreHardwareMonitor"
$BinDir = Join-Path $PayloadDir "bin"
$TaskXmlDir = Join-Path $PayloadDir "tasks"
$SensorsCopy = Join-Path $BinDir "evodevo_sensors.ps1"
$Venv = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$VenvPythonw = Join-Path $Venv "Scripts\pythonw.exe"
$Manifest = Join-Path $RepoRoot "scripts\win\requirements-windows.txt"
$Actions = Join-Path $RepoRoot "scripts\win\evodevo_actions.py"
$Button = Join-Path $RepoRoot "scripts\win\evodevo_button.ps1"
$SensorsScript = Join-Path $RepoRoot "scripts\win\evodevo_sensors.ps1"
$MachineLogDir = Join-Path $RepoRoot "results\a3\logs\_machine"
$PowerShellExe = "powershell.exe"
if ($env:SystemRoot) { $PowerShellExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe" }

# 3.2a: -EnvScript is dot-sourced inside a single-quoted PowerShell string, so no path in it may hold a quote.
if ($EnvScript) {
    if (-not [System.IO.Path]::IsPathRooted($EnvScript) -or $EnvScript.Contains("'") -or $RepoRoot.Contains("'")) {
        Die "-EnvScript must be an absolute path, and it and the repository path must not contain ' (got $EnvScript)"
    }
    if (-not (Test-Path -LiteralPath $EnvScript -PathType Leaf)) { Die "-EnvScript $EnvScript does not exist" }
}

function Task-Exec([string]$Action, [string]$Log) {
    # (command, arguments) of a user task. 3.2a, with -EnvScript: a hidden PowerShell dot-sources it and runs
    # python.exe (a console program, so PowerShell and the task wait for it, as for pythonw.exe without it).
    if (-not $EnvScript) { return @($VenvPythonw, ("`"$Actions`" $Action --log `"$Log`"")) }
    $inner = ". '$EnvScript'; & '$VenvPython' '$Actions' $Action --log '$Log'; exit `$LASTEXITCODE"
    return @($PowerShellExe, "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"$inner`"")
}

function Get-Desktop {
    $value = Sim-Value "desktop" ""
    if ($value) { return $value }
    return [Environment]::GetFolderPath("Desktop")
}

function Get-UserIdentity {
    $sid = Sim-Value "user_sid" ""
    if ($sid) { return @{ Sid = $sid; Name = (Sim-Value "user_name" "simulated") } }
    $id = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    return @{ Sid = $id.User.Value; Name = $id.Name }
}

function Test-Elevated {
    if ($Sim) { return [bool](Sim-Value "elevated" $false) }
    $id = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object System.Security.Principal.WindowsPrincipal($id)).IsInRole(
        [System.Security.Principal.WindowsBuiltInRole]::Administrator)
}

# --- task XML --------------------------------------------------------------------------------------
function Task-Settings([string]$TimeLimit, [bool]$Restart) {
    $restartXml = ""
    if ($Restart) { $restartXml = "<RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>" }
    return @"
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>$TimeLimit</ExecutionTimeLimit>
    <Priority>7</Priority>
    $restartXml
  </Settings>
"@
}

function Autoresume-TaskXml([string]$Sid) {
    $exec = Task-Exec "autoresume" (Join-Path $MachineLogDir "autoresume.log")
    $command = Xml-Escape $exec[0]
    $arguments = Xml-Escape $exec[1]
    $cwd = Xml-Escape $RepoRoot
    $settings = Task-Settings "PT30M" $false
    return @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>EvoDevo install.ps1 (F7)</Author>
    <Description>EvoDevo: relaunch a campaign that crashed or whose freeze ended (ctl autoresume). It never starts a campaign its owner stopped or drained. Installed by scripts\win\install.ps1; remove with install.ps1 -Uninstall.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled><UserId>$Sid</UserId><Delay>PT2M</Delay></LogonTrigger>
    <TimeTrigger><Enabled>true</Enabled><StartBoundary>2026-01-01T00:00:00</StartBoundary><Repetition><Interval>PT30M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition></TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>$Sid</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
$settings
  <Actions Context="Author">
    <Exec><Command>$command</Command><Arguments>$arguments</Arguments><WorkingDirectory>$cwd</WorkingDirectory></Exec>
  </Actions>
</Task>
"@
}

function Backup-TaskXml([string]$Sid) {
    # F10: daily at $BackupAt local time; StartWhenAvailable runs a missed backup at the next start.
    $exec = Task-Exec "backup" (Join-Path $MachineLogDir "backup_task.log")
    $command = Xml-Escape $exec[0]
    $arguments = Xml-Escape $exec[1]
    $cwd = Xml-Escape $RepoRoot
    $settings = Task-Settings "PT4H" $false
    return @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>EvoDevo install.ps1 (F10)</Author>
    <Description>EvoDevo: copy results\a3 and the Amendment 3 campaign folders to campaign.local.yaml backup_dir (robocopy; never deletes anything; never touches a campaign). Log: results\a3\logs\backup.log. Installed by scripts\win\install.ps1; remove with install.ps1 -Uninstall.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger><StartBoundary>2026-01-01T${BackupAt}:00</StartBoundary><Enabled>true</Enabled><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>$Sid</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
$settings
  <Actions Context="Author">
    <Exec><Command>$command</Command><Arguments>$arguments</Arguments><WorkingDirectory>$cwd</WorkingDirectory></Exec>
  </Actions>
</Task>
"@
}

function Sensors-Sddl([string]$Sid) {
    # Administrators and SYSTEM: full control. The owner: read and execute (schtasks /Run and /End from
    # ctl stop-oa and resume-after-oa), never write (the task runs as SYSTEM).
    return "D:(A;;FA;;;BA)(A;;FA;;;SY)(A;;GRGX;;;$Sid)"
}

function Sensors-TaskXml([string]$Sid) {
    $command = Xml-Escape $PowerShellExe
    $arguments = Xml-Escape ("-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden " +
        "-File `"$SensorsCopy`" -LibDir `"$LhmDir`" -Out `"$(Join-Path $EvoDir 'sensors.json')`"")
    $cwd = Xml-Escape $EvoDir
    $sddl = Xml-Escape (Sensors-Sddl $Sid)
    $settings = Task-Settings "PT0S" $true
    return @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>EvoDevo install.ps1 (F7)</Author>
    <Description>EvoDevo temperature bridge: writes the CPU temperature to %ProgramData%\EvoDevo\sensors.json every 5 s (LibreHardwareMonitorLib 0.9.6 on PawnIO) while a campaign runs. No trigger: the campaign launcher starts it and ctl stop-oa ends it. Installed by scripts\win\install.ps1; remove with install.ps1 -Uninstall.</Description>
    <SecurityDescriptor>$sddl</SecurityDescriptor>
  </RegistrationInfo>
  <Triggers />
  <Principals>
    <Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal>
  </Principals>
$settings
  <Actions Context="Author">
    <Exec><Command>$command</Command><Arguments>$arguments</Arguments><WorkingDirectory>$cwd</WorkingDirectory></Exec>
  </Actions>
</Task>
"@
}

function Register-Task([string]$Name, [string]$Xml, [string]$Dir = "") {
    # F8b (B3): the elevated step writes its XML in the admin-only $TaskXmlDir, never in the user's %TEMP%,
    # where another program could swap it between writing and schtasks /Create.
    if (-not $Dir) { $Dir = [System.IO.Path]::GetTempPath() }
    $file = Join-Path $Dir ("evodevo_task_" + ($Name -replace "\W", "_") + ".xml")
    if ($Sim -and (Has-Prop $Sim "task_dir")) {
        $file = Join-Path $Sim.task_dir (($Name -replace "\W", "_") + ".xml")
    }
    Write-File $file $Xml "unicode"
    $result = Invoke-Native "schtasks.exe" @("/Create", "/TN", $Name, "/XML", $file, "/F") -Changes -AllowFail
    if (-not $Sim -and -not $DryRun) { Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue }
    return $result
}

function Task-Exists([string]$Name) {
    $result = Invoke-Native "schtasks.exe" @("/Query", "/TN", $Name) -AllowFail
    return ($result.Code -eq 0)
}

function Remove-Task([string]$Name, [bool]$Required = $false) {
    if (-not (Task-Exists $Name)) { Ok "task '$Name' not present"; return }
    [void](Invoke-Native "schtasks.exe" @("/End", "/TN", $Name) -Changes -AllowFail)
    $result = Invoke-Native "schtasks.exe" @("/Delete", "/TN", $Name, "/F") -Changes -AllowFail
    if ($result.Code -eq 0) { Ok "task '$Name' removed" }
    elseif ($Required) { Die "could not remove task '$Name': $($result.Out)" }
    else { Warn "could not remove task '$Name': $($result.Out)" }
}

function Set-TaskSddl([string]$Name, [string]$Sddl) {
    # The XML's SecurityDescriptor is applied at registration; set it again through the COM API so it
    # holds whatever schtasks did with it.
    if ($Recording) { Record "sddl" "$Name $Sddl"; return $true }
    try {
        $service = New-Object -ComObject "Schedule.Service"
        $service.Connect()
        $task = $service.GetFolder("\").GetTask($Name)
        $task.SetSecurityDescriptor($Sddl, 0)
        return $true
    } catch {
        Warn "could not set the access rights of '$Name' ($_); ctl stop-oa may report the sensors task as FAILED"
        return $false
    }
}

# --- shortcuts -------------------------------------------------------------------------------------
function New-Shortcut([string]$Name, [string]$Action) {
    $path = Join-Path (Get-Desktop) "$Name.lnk"
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$Button`" -Action $Action"
    if ($EnvScript) {  # 3.2a: the same, after dot-sourcing the environment file
        $arguments = "-NoProfile -ExecutionPolicy Bypass -Command `". '$EnvScript'; & '$Button' -Action $Action`""
    }
    if ($Recording) {
        Record "shortcut" "$path -> $PowerShellExe $arguments"
        if ($Sim) { Set-Content -LiteralPath $path -Value "$PowerShellExe $arguments" -Encoding ASCII }
        return
    }
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $PowerShellExe
    $link.Arguments = $arguments
    $link.WorkingDirectory = $RepoRoot
    $link.Description = "$Name (EvoDevo; see docs\campaign_prep\a3\TEAM_GUIDE.md)"
    $link.Save()
}

function Remove-Shortcut([string]$Name) {
    $path = Join-Path (Get-Desktop) "$Name.lnk"
    if (Test-Path -LiteralPath $path) {
        if ($DryRun -and -not $Sim) { Record "delete" $path; return }
        Remove-Item -LiteralPath $path -Force
        Ok "removed shortcut '$Name'"
    }
}

# --- power plan ------------------------------------------------------------------------------------
function Get-ActiveScheme {
    $out = (Invoke-Native "powercfg.exe" @("/getactivescheme")).Out
    $match = [regex]::Match($out, "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
    if (-not $match.Success) { Die "cannot read the active power plan from: $out" }
    return $match.Value.ToLowerInvariant()
}

function Get-MaxProcessorAc([string]$Scheme) {
    $out = (Invoke-Native "powercfg.exe" @("/query", $Scheme, "SUB_PROCESSOR")).Out
    # Select PROCTHROTTLEMAX by GUID because Windows translates the heading and the AC/DC labels.
    $guid = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}'
    $section = [regex]::Match($out, "(?ims)^[^\r\n]*bc5038f7-23e0-4960-96da-33abaf5935ec[^\r\n]*\r?\n(.*?)(?=^[^\r\n]*${guid}|\z)")
    $values = [regex]::Matches($section.Groups[1].Value, "(?m):[ \t]*0x([0-9a-fA-F]{8})[ \t]*\r?$")
    if ($values.Count -lt 2) { Die "cannot read the maximum processor state from powercfg: $out" }
    return [Convert]::ToInt32($values[$values.Count - 2].Groups[1].Value, 16)
}

# Hybrid Intel: PROCTHROTTLEMAX governs the E-cores (efficiency class 0) and PROCTHROTTLEMAX1 the
# P-cores (class 1). Its GUID ends in ...ed. $null: this Windows has no such setting (not hybrid-aware).
function Get-MaxProcessor1Ac([string]$Scheme) {
    $out = (Invoke-Native "powercfg.exe" @("/qh", $Scheme, "SUB_PROCESSOR", "PROCTHROTTLEMAX1") -AllowFail).Out
    $guid = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}'
    $section = [regex]::Match($out, "(?ims)^[^\r\n]*bc5038f7-23e0-4960-96da-33abaf5935ed[^\r\n]*\r?\n(.*?)(?=^[^\r\n]*${guid}|\z)")
    $values = [regex]::Matches($section.Groups[1].Value, "(?m):[ \t]*0x([0-9a-fA-F]{8})[ \t]*\r?$")
    if ($values.Count -lt 2) { return $null }
    return [Convert]::ToInt32($values[$values.Count - 2].Groups[1].Value, 16)
}

function Set-MaxProcessorAc([string]$Scheme, [int]$Value, [switch]$PCores) {
    [void](Invoke-Native "powercfg.exe" @("/setacvalueindex", $Scheme, "SUB_PROCESSOR", "PROCTHROTTLEMAX", "$Value") -Changes)
    if ($PCores) {
        [void](Invoke-Native "powercfg.exe" @("/setacvalueindex", $Scheme, "SUB_PROCESSOR", "PROCTHROTTLEMAX1", "$Value") -Changes)
    }
    $active = Get-ActiveScheme
    if ($active -eq $Scheme) { [void](Invoke-Native "powercfg.exe" @("/setactive", $Scheme) -Changes) }
}

# --- the elevated part -----------------------------------------------------------------------------
function Protect-InstallFolder {
    if ($Sim -or $DryRun) {
        Record "acl" "$EvoDir : Administrators and SYSTEM full control, Users read and execute"
        Ensure-Dir $EvoDir
        return
    }
    $security = New-Object System.Security.AccessControl.DirectorySecurity
    $security.SetSecurityDescriptorSddlForm("O:BAG:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;0x1200a9;;;BU)")
    $folder = [IO.Directory]::CreateDirectory($EvoDir, $security)
    if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "$EvoDir is a reparse point" }
    Set-Acl -LiteralPath $EvoDir -AclObject $security
}

function Write-InstallState($State) {
    $temporary = Join-Path $EvoDir ("state-" + [Guid]::NewGuid().ToString("N") + ".tmp")
    if ($DryRun -and -not $Sim) { Record "write" $StatePath; return }
    Write-File $temporary ($State | ConvertTo-Json -Depth 5)
    if (Test-Path -LiteralPath $StatePath) {
        $existing = Get-Item -LiteralPath $StatePath -Force
        if ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "$StatePath is a reparse point" }
        $backup = "$temporary.bak"
        [IO.File]::Replace($temporary, $StatePath, $backup)
        Remove-Item -LiteralPath $backup -Force
    } else {
        [IO.File]::Move($temporary, $StatePath)
    }
}

function Invoke-ElevatedInstall([string]$Sid, [bool]$WithUserTask) {
    $result = [ordered]@{ ok = $true; notes = @() }
    Step "Folder $EvoDir (Administrators and SYSTEM write, users read)"
    Protect-InstallFolder
    # Fresh paths inherit the protected ACL. Never reuse components of F7's previously writable payload.
    Ensure-Dir $PayloadDir
    Ensure-Dir $LhmDir
    Ensure-Dir $BinDir
    Ensure-Dir $TaskXmlDir
    Ok $EvoDir

    Step "Sensor bridge script for the SYSTEM task (pinned sha256)"
    $source = Get-Sha256 $SensorsScript
    if ($Checking -and $source -ne $SensorsScriptSha256) {
        Die "scripts\win\evodevo_sensors.ps1 sha256 is $source, not the pinned $SensorsScriptSha256 (an edited checkout?)"
    }
    if ((Get-Sha256 $SensorsCopy) -ne $SensorsScriptSha256) {
        if ($DryRun -and -not $Sim) { Record "copy" "$SensorsScript -> $SensorsCopy" }
        else { Copy-Item -LiteralPath $SensorsScript -Destination $SensorsCopy -Force }
    }
    if ($Checking -and (Get-Sha256 $SensorsCopy) -ne $SensorsScriptSha256) { Die "the copy $SensorsCopy is not the pinned script" }
    Ok "$SensorsCopy ($SensorsScriptSha256)"

    Step "LibreHardwareMonitorLib 0.9.6 (pinned sha256)"
    $dll = Join-Path $LhmDir "LibreHardwareMonitorLib.dll"
    $zip = Join-Path $PayloadDir "LibreHardwareMonitor.zip"
    $oldState = Read-State $StatePath
    $cachedZip = Join-Path $EvoDir "LibreHardwareMonitor.zip"
    if ((Has-Prop $oldState "payload") -and $oldState.payload -match '^payload-[a-f0-9]{32}$') {
        $cachedZip = Join-Path (Join-Path $EvoDir $oldState.payload) "LibreHardwareMonitor.zip"
    }
    if ((Get-Sha256 $cachedZip) -eq $LhmZipSha256 -and $Checking) {
        Copy-Item -LiteralPath $cachedZip -Destination $zip
    } else {
        Get-Download $LhmUrl $zip
    }
    if ($Checking) {
        $got = Get-Sha256 $zip
        if ($got -ne $LhmZipSha256) {
            Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
            Die "LibreHardwareMonitor.zip sha256 is $got, not the pinned $LhmZipSha256 (deleted; nothing installed)"
        }
        Expand-Archive -LiteralPath $zip -DestinationPath $LhmDir
        if (-not $Sim) { Get-ChildItem -LiteralPath $LhmDir -Recurse | Unblock-File }
        $gotDll = Get-Sha256 $dll
        if ($gotDll -ne $LhmDllSha256) { Die "LibreHardwareMonitorLib.dll sha256 is $gotDll, not the pinned $LhmDllSha256" }
        $allowed = @(Get-ChildItem -LiteralPath $LhmDir -File -Filter "*.dll" | ForEach-Object { $_.Name })
        Write-File (Join-Path $LhmDir "dependencies.json") (ConvertTo-Json -InputObject $allowed)
    }
    Ok "verified: zip $LhmZipSha256, DLL $LhmDllSha256"

    Step "PawnIO driver 2.1.0"
    $pawn = $false
    if ($Sim) { $pawn = [bool](Sim-Value "pawnio_installed" $false) }
    else {
        $pawn = [bool](Get-Service -Name "PawnIO" -ErrorAction SilentlyContinue)
        if (-not $pawn) { $pawn = Test-Path -LiteralPath (Join-Path $env:ProgramFiles "PawnIO") }
    }
    if ($pawn) {
        Ok "already installed"
    } else {
        $setup = Join-Path $PayloadDir "PawnIO_setup.exe"
        if ((Get-Sha256 $setup) -ne $PawnIoSha256) { Get-Download $PawnIoUrl $setup }
        $got = Get-Sha256 $setup
        if ($Checking -and $got -ne $PawnIoSha256) {
            Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
            Die "PawnIO_setup.exe sha256 is $got, not the pinned $PawnIoSha256 (deleted; not run)"
        }
        Info "starting the PawnIO installer in its own window: click through it (Install), then close it"
        [void](Invoke-Native $setup @() -Changes -AllowFail)
        $result.notes += "PawnIO installer run"
    }

    Step "Scheduled task '$SensorsTask' (SYSTEM, highest privileges, started with a campaign)"
    [void](Invoke-Native "icacls.exe" @($PayloadDir, "/setowner", "*S-1-5-32-544", "/T") -Changes)
    if (Task-Exists $SensorsTask) {
        [void](Invoke-Native "schtasks.exe" @("/End", "/TN", $SensorsTask) -Changes -AllowFail)
    }
    $reg = Register-Task $SensorsTask (Sensors-TaskXml $Sid) $TaskXmlDir
    if ($reg.Code -ne 0) { Die "could not register '$SensorsTask': $($reg.Out)" }
    [void](Set-TaskSddl $SensorsTask (Sensors-Sddl $Sid))
    Ok "registered for on-demand use with a running campaign; the owner may run and end it"

    if ($WithUserTask) {
        Step "Scheduled task '$AutoresumeTask' (registered elevated for $Sid)"
        $reg = Register-Task $AutoresumeTask (Autoresume-TaskXml $Sid) $TaskXmlDir
        if ($reg.Code -ne 0) { Die "could not register '$AutoresumeTask': $($reg.Out)" }
        Ok "registered"
        Step "Scheduled task '$BackupTask' (registered elevated for $Sid)"
        $reg = Register-Task $BackupTask (Backup-TaskXml $Sid) $TaskXmlDir
        if ($reg.Code -ne 0) { Die "could not register '$BackupTask': $($reg.Out)" }
        Ok "registered"
    }

    Step "Power: maximum processor state on AC = $MaxProcessorStateAc % (turbo off)"
    $state = Read-State $StatePath
    $scheme = Get-ActiveScheme
    $current = Get-MaxProcessorAc $scheme
    $current1 = Get-MaxProcessor1Ac $scheme
    $schemes = Saved-Schemes $state
    if (Has-Prop $schemes $scheme) {
        Info "original value already saved ($($schemes.$scheme.ac_max_processor_state) % on plan $scheme); not overwritten"
    } else {
        if (@($schemes.PSObject.Properties).Count -gt 0) { Warn "the active power plan changed since the last install; plan $scheme is saved too" }
        # F8b (S8): one original value per plan, written once; -Uninstall restores every plan it changed.
        $schemes | Add-Member -NotePropertyName $scheme -NotePropertyValue ([ordered]@{
            ac_max_processor_state = $current; saved_at = (Get-Date).ToString("s") })
        Info "saved the original value: $current % on plan $scheme"
    }
    # An install from before the P-core cap saved only the first value: keep it, add the second once.
    if (($null -ne $current1) -and -not (Has-Prop ([pscustomobject]$schemes.$scheme) "ac_max_processor_state_1")) {
        $saved = [ordered]@{ ac_max_processor_state = $schemes.$scheme.ac_max_processor_state
                             saved_at = $schemes.$scheme.saved_at; ac_max_processor_state_1 = $current1 }
        $schemes.$scheme = $saved
        Info "saved the original P-core value: $current1 % on plan $scheme"
    }
    Set-StateValue $state "power_schemes" $schemes
    Set-StateValue $state "power" ([ordered]@{ scheme = $scheme; ac_max_processor_state = $schemes.$scheme.ac_max_processor_state;
                                               saved_at = $schemes.$scheme.saved_at })
    $hybrid = ($null -ne $current1)
    if (($current -ne $MaxProcessorStateAc) -or ($hybrid -and $current1 -ne $MaxProcessorStateAc)) {
        Set-MaxProcessorAc $scheme $MaxProcessorStateAc -PCores:$hybrid
    }
    Ok "plan $scheme, AC maximum processor state $MaxProcessorStateAc % (was $current %)"
    if ($hybrid) { Ok "plan $scheme, AC maximum processor state of the P-cores $MaxProcessorStateAc % (was $current1 %)" }
    Set-StateValue $state "payload" (Split-Path -Leaf $PayloadDir)
    Set-StateValue $state "installed_at" (Get-Date).ToString("s")
    Set-StateValue $state "repo_root" $RepoRoot
    Write-InstallState $state
    return $result
}

function Saved-Schemes($State) {
    # F8b (S8): {plan GUID: {ac_max_processor_state, saved_at}}; F7's single "power" entry is carried over.
    $schemes = New-Object PSObject
    if ((Has-Prop $State "power_schemes") -and $State.power_schemes) {
        foreach ($prop in $State.power_schemes.PSObject.Properties) {
            $schemes | Add-Member -NotePropertyName $prop.Name -NotePropertyValue $prop.Value
        }
    }
    if ((Has-Prop $State "power") -and $State.power -and (Has-Prop $State.power "scheme") -and
            -not (Has-Prop $schemes $State.power.scheme)) {
        $schemes | Add-Member -NotePropertyName $State.power.scheme -NotePropertyValue ([ordered]@{
            ac_max_processor_state = $State.power.ac_max_processor_state; saved_at = $State.power.saved_at })
    }
    return $schemes
}

function Invoke-ElevatedUninstall {
    Step "Scheduled tasks"
    Remove-Task $SensorsTask $true
    # F8b (S8): when registering it as the owner failed, the elevated step registered the autoresume task,
    # and only an elevated process may delete it again (F10: the same for the backup task).
    Remove-Task $AutoresumeTask $true
    Remove-Task $BackupTask $true
    Step "Power: restore the saved maximum processor state"
    Protect-InstallFolder
    $state = Read-State $StatePath
    $schemes = Saved-Schemes $state
    $names = @($schemes.PSObject.Properties | ForEach-Object { $_.Name })
    if ($names.Count -eq 0) {
        Ok "nothing saved, nothing to restore"
        return @{ ok = $true; notes = @() }
    }
    $active = Get-ActiveScheme
    foreach ($name in $names) {
        $value = [int]$schemes.$name.ac_max_processor_state
        [void](Invoke-Native "powercfg.exe" @("/setacvalueindex", $name, "SUB_PROCESSOR", "PROCTHROTTLEMAX", "$value") -Changes)
        Ok "plan ${name}: AC maximum processor state back to $value %"
        if (Has-Prop ([pscustomobject]$schemes.$name) "ac_max_processor_state_1") {
            $value1 = [int]$schemes.$name.ac_max_processor_state_1
            [void](Invoke-Native "powercfg.exe" @("/setacvalueindex", $name, "SUB_PROCESSOR", "PROCTHROTTLEMAX1", "$value1") -Changes)
            Ok "plan ${name}: AC maximum processor state of the P-cores back to $value1 %"
        }
    }
    [void](Invoke-Native "powercfg.exe" @("/setactive", $active) -Changes)
    Set-StateValue $state "power" $null
    Set-StateValue $state "power_schemes" $null
    Set-StateValue $state "uninstalled_at" (Get-Date).ToString("s")
    Write-InstallState $state
    return @{ ok = $true; notes = @() }
}

if ($ElevatedPart) {
    try {
        if ($Uninstall) { $out = Invoke-ElevatedUninstall } else { $out = Invoke-ElevatedInstall $UserSid ([bool]$RegisterUserTask) }
        Write-ElevatedResult $out
        exit 0
    } catch {
        Write-Host "ELEVATED STEP FAILED: $_" -ForegroundColor Red
        try { Write-ElevatedResult @{ ok = $false; error = "$_" } }
        catch { Warn "could not write the status file: $_" }
        if (-not $Sim) { [void](Read-Host "Press Enter to close this window") }
        exit 1
    }
}

function Invoke-Elevated([string]$Sid, [string]$Name, [bool]$WithUserTask) {
    $resultFile = Join-Path ([System.IO.Path]::GetTempPath()) ("evodevo_install_" + [guid]::NewGuid().ToString("N") + ".json")
    if ($Sim -or (Test-Elevated)) {
        if ($Sim) { Record "elevate" "in-process (simulated UAC)" }
        if ($Uninstall) { $out = Invoke-ElevatedUninstall } else { $out = Invoke-ElevatedInstall $Sid $WithUserTask }
        return $out
    }
    if ($DryRun) {
        Record "elevate" "one UAC prompt: $PSCommandPath -ElevatedPart"
        return @{ ok = $true; notes = @() }
    }
    $arguments = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-ElevatedPart",
                   "-RepoRoot", "`"$RepoRoot`"", "-UserSid", $Sid, "-UserName", "`"$Name`"",
                   "-ResultFile", "`"$resultFile`"")
    if ($Uninstall) { $arguments += "-Uninstall" }
    if ($WithUserTask) { $arguments += "-RegisterUserTask" }
    Info "asking for administrator rights once (UAC) for: sensors task, LibreHardwareMonitor, PawnIO, power setting"
    try {
        $process = Start-Process -FilePath $PowerShellExe -ArgumentList $arguments -Verb RunAs -Wait -PassThru
    } catch {
        Die "administrator rights were not given (UAC cancelled?): $_"
    }
    if (-not (Test-Path -LiteralPath $resultFile)) { Die "the elevated step did not report back (exit $($process.ExitCode))" }
    $out = Get-Content -LiteralPath $resultFile -Raw | ConvertFrom-Json
    Remove-Item -LiteralPath $resultFile -ErrorAction SilentlyContinue
    if (-not $out.ok) { Die "the elevated step failed: $($out.error)" }
    return $out
}

# --- the user part ---------------------------------------------------------------------------------
$OnWindows = $true
if (Get-Variable -Name IsWindows -ErrorAction SilentlyContinue) { $OnWindows = [bool]$IsWindows }
if (-not $OnWindows -and -not $Sim) { Die "this script sets up Windows run machines (use -Simulate FILE for tests)" }

$User = Get-UserIdentity
Write-Host "EvoDevo Windows setup (F7) - repository $RepoRoot - user $($User.Name)" -ForegroundColor Cyan
if ($DryRun) { Write-Host "DRY RUN: nothing is changed" -ForegroundColor Yellow }
if ((Test-Elevated) -and -not $Sim) {
    Warn "this window runs as administrator; tasks and shortcuts are set up for $($User.Name). A normal window is preferred."
}

if ($Uninstall) {
    Step "Desktop shortcuts"
    foreach ($name in $Shortcuts.Keys) { Remove-Shortcut $name }
    Ok "shortcuts removed (if they were there)"
    Step "Scheduled task '$AutoresumeTask'"
    Remove-Task $AutoresumeTask
    Step "Scheduled task '$BackupTask'"
    Remove-Task $BackupTask
    if ($NoAdmin) { Info "-NoAdmin: no elevated part to undo (nothing elevated was installed)" }
    else { [void](Invoke-Elevated $User.Sid $User.Name $false) }
    Write-Host ""
    Write-Host "UNINSTALL DONE. The repository, .venv, results and the PawnIO driver are untouched." -ForegroundColor Green
    Write-Host "A running campaign was not stopped (use the Stop for OA shortcut before uninstalling, next time)."
    exit 0
}

# 1. prerequisites -------------------------------------------------------------------------------------
Step "1. Prerequisites"
if ($RepoRoot -match "\s") { Missing "the repository path has a space: $RepoRoot" "clone it to C:\evodevo\EvoGym_Project" }
# F8b (N7): OneDrive holds file handles while it syncs (a replace can fail) and would upload every result.
foreach ($oneDrive in @((Sim-Value "onedrive" $env:OneDrive), $env:OneDriveConsumer, $env:OneDriveCommercial)) {
    if (-not $oneDrive) { continue }
    $root = $oneDrive.TrimEnd("\")
    if ($RepoRoot -eq $root -or $RepoRoot.StartsWith($root + "\", [StringComparison]::OrdinalIgnoreCase)) {
        Missing "the repository is inside OneDrive ($oneDrive): $RepoRoot" "clone it to C:\evodevo\EvoGym_Project"
        break
    }
}
if (Test-Tool "git") {
    $autocrlf = (Invoke-Native "git" @("-C", $RepoRoot, "config", "--get", "core.autocrlf") -AllowFail).Out.Trim()
    if ($autocrlf -ne "false") { Missing "git core.autocrlf is '$autocrlf', must be false" "git config --global core.autocrlf false" }
    else { Ok "git core.autocrlf false" }
    $longpaths = (Invoke-Native "git" @("-C", $RepoRoot, "config", "--get", "core.longpaths") -AllowFail).Out.Trim()
    if ($longpaths -ne "true") { Missing "git core.longpaths is '$longpaths', must be true" "git config --global core.longpaths true" }
    else { Ok "git core.longpaths true" }
} else {
    Missing "Git for Windows" $Winget["git"]
}
$vswhere = ""
if (${env:ProgramFiles(x86)}) { $vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe" }
$vsPath = ""
if ($NoAdmin) {
    Info "-NoAdmin: Visual Studio Build Tools and CMake are not needed (EvoGym comes from the pinned PyPI wheel)"
} else {
if ($Sim) {
    $vsPath = [string](Sim-Value "vs_path" "")
} elseif ($vswhere -and (Test-Path -LiteralPath $vswhere)) {
    $vsPath = (Invoke-Native $vswhere @("-products", "*", "-version", "[17.0,18.0)", "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath", "-latest") -AllowFail).Out.Trim()
}
if ($vsPath) { Ok "Visual Studio 2022 C++ build tools: $vsPath" } else { Missing "Visual Studio 2022 Build Tools with C++ (MSVC v143)" $Winget["vs"] }
if (Test-Tool "cmake") { Ok "cmake: $((Invoke-Native 'cmake' @('--version') -AllowFail).Out.Split("`n")[0])" } else { Missing "CMake" $Winget["cmake"] }
}
if (Test-Tool "uv") { Ok "uv: $((Invoke-Native 'uv' @('--version') -AllowFail).Out.Trim())" } else { Missing "uv" $Winget["uv"] }
if ($script:Problems.Count -gt 0) {
    Write-Host ""
    Write-Host "Install what is missing (commands above), open a NEW PowerShell window, and run this script again." -ForegroundColor Red
    Die "$($script:Problems.Count) prerequisite(s) missing; nothing was changed"
}

# 2. python, libraries, evogym ------------------------------------------------------------------------
if ($SkipBuild) {
    Step "2. Python and libraries: skipped (-SkipBuild)"
} else {
    Step "2a. Python $PythonVersion venv"
    $haveVenv = Test-Path -LiteralPath $VenvPython
    if ($haveVenv) {
        $version = (Invoke-Native $VenvPython @("--version") -AllowFail).Out.Trim()
        if ($version -ne "Python $PythonVersion") {
            Die ".venv has '$version', not Python $PythonVersion. Rename or delete .venv yourself and run this again."
        }
        Ok ".venv: $version"
    } else {
        [void](Invoke-Native "uv" @("python", "install", $PythonVersion) -Changes)
        [void](Invoke-Native "uv" @("venv", "--python", $PythonVersion, "--seed", $Venv) -Changes -Cwd $RepoRoot)
        Ok "created .venv with uv's Python $PythonVersion"
    }

    Step "2b. EvoGym source at $EvoGymCommit"
    $evo = Join-Path $RepoRoot "external\evogym"
    if (-not (Test-Path -LiteralPath (Join-Path $evo ".git"))) {
        [void](Invoke-Native "git" @("clone", "-c", "core.autocrlf=false", $EvoGymUrl, $evo) -Changes)
        [void](Invoke-Native "git" @("-C", $evo, "checkout", $EvoGymCommit) -Changes)
    }
    $head = (Invoke-Native "git" @("-C", $evo, "rev-parse", "HEAD") -AllowFail).Out.Trim()
    if ($Checking -and $head -ne $EvoGymCommit) { Die "external\evogym is at '$head', not $EvoGymCommit" }
    $paths = @($EvoGymSubmodules | ForEach-Object { $_.Path })
    [void](Invoke-Native "git" (@("-C", $evo, "submodule", "update", "--init") + $paths) -Changes)
    $status = (Invoke-Native "git" @("-C", $evo, "submodule", "status") -AllowFail).Out
    foreach ($sub in $EvoGymSubmodules) {
        $line = ($status -split "`n" | Where-Object { $_ -match [regex]::Escape($sub.Path) } | Select-Object -First 1)
        if ($Checking -and (-not $line -or $line -notmatch ("^ " + $sub.Commit))) {
            Die "submodule $($sub.Path) is not at $($sub.Commit): '$line'"
        }
    }
    Ok "external\evogym at $EvoGymCommit with its three simulator submodules"

    Step "2c. Libraries at the lab's exact versions"
    $check = Invoke-Native $VenvPython @($Actions, "check-env", "--python", $VenvPython) -AllowFail
    if ($check.Code -eq 0) {
        Ok "already exactly the lab manifest; nothing to install"
    } else {
        [void](Invoke-Native $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "--no-deps",
            $TorchPin, "--index-url", $TorchIndex) -Changes)
        [void](Invoke-Native $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "--no-deps",
            "-r", $Manifest) -Changes)
        $evoVersion = (Invoke-Native $VenvPython @("-c", "import importlib.metadata as m; print(m.version('evogym'))") -AllowFail)
        if (($evoVersion.Code -ne 0 -or $evoVersion.Out.Trim() -ne "2.0.0") -and $NoAdmin) {
            Step "2d. EvoGym 2.0.0 from the pinned PyPI wheel (-NoAdmin: nothing is built)"
            $pinFile = Join-Path ([System.IO.Path]::GetTempPath()) "evodevo_evogym_wheel.txt"
            Write-File $pinFile "$EvoGymWheelPin --hash=sha256:$EvoGymWheelSha256`n"
            [void](Invoke-Native $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "--no-deps",
                "--only-binary=:all:", "--require-hashes", "-r", $pinFile) -Changes)
            Ok "evogym 2.0.0 installed from the PyPI wheel (sha256 $EvoGymWheelSha256)"
        } elseif ($evoVersion.Code -ne 0 -or $evoVersion.Out.Trim() -ne "2.0.0") {
            Step "2d. Build EvoGym 2.0.0 (several minutes)"
            $devShell = $vsPath.TrimEnd("\") + "\Common7\Tools\Launch-VsDevShell.ps1"
            $wheels = "C:\evodevo\wheels"
            $buildScript = @"
`$ErrorActionPreference = 'Stop'
& '$devShell' -Arch amd64 -HostArch amd64 -SkipAutomaticLocation | Out-Null
`$cmake = (cmake --version | Select-Object -First 1)
if (`$cmake -match 'version 4\.') { `$env:CMAKE_POLICY_VERSION_MINIMUM = '3.5' }
New-Item -ItemType Directory -Force '$wheels' | Out-Null
& '$VenvPython' -m pip wheel --disable-pip-version-check --no-deps -w '$wheels' '$evo'
if (`$LASTEXITCODE -ne 0) { exit `$LASTEXITCODE }
`$wheel = (Get-ChildItem '$wheels\evogym-2.0.0-cp310-cp310-win_amd64.whl').FullName
& '$VenvPython' -m pip install --disable-pip-version-check --no-deps --force-reinstall `$wheel
exit `$LASTEXITCODE
"@
            $buildFile = Join-Path ([System.IO.Path]::GetTempPath()) "evodevo_build_evogym.ps1"
            Write-File $buildFile $buildScript
            [void](Invoke-Native $PowerShellExe @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $buildFile) -Changes -Cwd $RepoRoot)
            $dirty = (Invoke-Native "git" @("-C", $evo, "status", "--short") -AllowFail).Out.Trim()
            if ($dirty) { Warn "external\evogym has changes after the build (it should not): $dirty" }
            Ok "EvoGym wheel built and installed (record its sha256 in results\a3\machine_reports\, WINDOWS_SETUP.md section 4)"
        }
        [void](Invoke-Native $VenvPython @("-m", "pip", "check") -Changes)
    }

    Step "2e. Smoke test and manifest"
    $smoke = "import evogym, evogym.envs, gymnasium as gym, numpy as np; from evogym import sample_robot; body, conn = sample_robot((5, 5)); env = gym.make('Walker-v0', body=body); env.reset(seed=0); [env.step(env.action_space.sample()) for _ in range(100)]; import torch; print('evogym OK', torch.__version__, np.__version__)"
    $out = Invoke-Native $VenvPython @("-c", $smoke) -AllowFail
    if ($Checking -and $out.Code -ne 0) { Die "the EvoGym smoke test failed:`n$($out.Out)" }
    Ok "smoke test: $($out.Out.Trim())"
    $check = Invoke-Native $VenvPython @($Actions, "check-env", "--python", $VenvPython) -AllowFail
    Write-Host ($check.Out -replace "(?m)^", "       ")
    if ($Checking -and $check.Code -ne 0) { Die "pip list differs from the lab manifest (above); nothing else was set up" }
    Ok "pip list --format=freeze equals the manifest"
}

# 3. the user task and shortcuts ------------------------------------------------------------------------
Step "3. Scheduled task '$AutoresumeTask' (you, at logon and every 30 minutes)"
Ensure-Dir $MachineLogDir
$needElevatedUserTask = (Test-Elevated) -and -not $NoAdmin
if ($needElevatedUserTask) {
    Info "this window is elevated; task XML will be written to the protected folder"
} else {
    $reg = Register-Task $AutoresumeTask (Autoresume-TaskXml $User.Sid)
    if ($reg.Code -eq 0) { Ok "registered: evodevo_actions.py autoresume (log results\a3\logs\_machine\autoresume.log)" }
    elseif ($NoAdmin) { Die "Windows refused '$AutoresumeTask' without administrator rights ($($reg.Out.Trim())); -NoAdmin has no elevated step" }
    else {
        Warn "registering it without administrator rights failed ($($reg.Out.Trim())); the elevated step registers it"
        $needElevatedUserTask = $true
    }
}
Step "3b. Scheduled task '$BackupTask' (you, every day at $BackupAt)"
if ($needElevatedUserTask) {
    Info "registered by the elevated step, with '$AutoresumeTask'"
} else {
    $reg = Register-Task $BackupTask (Backup-TaskXml $User.Sid)
    if ($reg.Code -eq 0) { Ok "registered: evodevo_actions.py backup (log results\a3\logs\backup.log)" }
    elseif ($NoAdmin) { Die "Windows refused '$BackupTask' without administrator rights ($($reg.Out.Trim())); -NoAdmin has no elevated step" }
    else {
        Warn "registering it without administrator rights failed ($($reg.Out.Trim())); the elevated step registers it"
        $needElevatedUserTask = $true
    }
}

Step "4. Desktop shortcuts"
foreach ($name in $Shortcuts.Keys) { New-Shortcut $name $Shortcuts[$name] }
Ok ("on " + (Get-Desktop) + ": " + (($Shortcuts.Keys | ForEach-Object { $_ }) -join ", "))

if ($NoAdmin) {
    Step "5. Administrator part: skipped (-NoAdmin)"
    Info "not installed: the '$SensorsTask' task, LibreHardwareMonitor and PawnIO (no CPU temperature), the power-plan cap"
    Info "set heat_fallback: alert_only, rest_every_minutes: 0 and workers_day = workers_night in campaign.local.yaml"
} else {
    Step "5. Administrator part (one UAC prompt)"
    [void](Invoke-Elevated $User.Sid $User.Name $needElevatedUserTask)
}

Write-Host ""
Write-Host "SETUP DONE." -ForegroundColor Green
Write-Host "Next (docs\campaign_prep\a3\TEAM_GUIDE.md and WINDOWS_SETUP.md):"
Write-Host "  - Tejeshwar puts campaign.local.yaml in place and starts the campaign;"
Write-Host "  - set sleep 'never' on AC, lid 'do nothing' on AC, and pause Windows Update for the campaign;"
Write-Host "  - keep the laptop plugged in."
exit 0
