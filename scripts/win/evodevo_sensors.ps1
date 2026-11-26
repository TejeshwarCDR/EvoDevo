<#
EvoDevo temperature bridge (Amendment 3, F4). ASCII only, Windows PowerShell 5.1.

Runs as the elevated scheduled task "EvoDevo sensors" (installed by F7). Every
-IntervalS seconds (default 5) it reads the CPU temperatures through
LibreHardwareMonitorLib on the PawnIO driver and writes

    %ProgramData%\EvoDevo\sensors.json

with the package temperature (Intel "CPU Package", AMD "Core (Tctl/Tdie)"),
the hottest core and a timestamp. The scheduler's heat governor reads that
file (evodevo/campaign/machine.py read_sensors_file). When no temperature can
be read (the PawnIO driver is missing or blocked, the CPU is unsupported, the
library is missing or its sha256 does not match the pinned one), it writes
status "unavailable" with the reason, and keeps trying.

Pinned library: LibreHardwareMonitor v0.9.6 (uses PawnIO, not WinRing0), from
https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/LibreHardwareMonitor.zip
(zip sha256 086d9f1b5a99e643edc2cfaaac16051685b551e4c5ac0b32a57c58c0e529c001), unpacked
into -LibDir. See docs/campaign_prep/a3/WINDOWS_SETUP.md section 9.

Usage (elevated):
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\win\evodevo_sensors.ps1 [-Once]

Test hook: -FakeSensors FILE reads a JSON list of {"Name": ..., "Value": ...}
CPU temperature sensors instead of the library (no driver, no elevation).
#>
param(
    [string]$LibDir = '',
    [string]$Out = '',
    [double]$IntervalS = 5,
    [switch]$Once,
    [string]$FakeSensors = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$ProgramDataDir = $env:ProgramData
if (-not $ProgramDataDir) { $ProgramDataDir = 'C:\ProgramData' }
# [IO.Path]::Combine, not Join-Path: Join-Path refuses a drive that does not exist (tests off Windows).
if (-not $LibDir) {
    $LibDir = [IO.Path]::Combine($ProgramDataDir, 'EvoDevo', 'LibreHardwareMonitor')
    $statePath = [IO.Path]::Combine($ProgramDataDir, 'EvoDevo', 'install_state.json')
    if (Test-Path -LiteralPath $statePath) {
        $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        if ($state.PSObject.Properties['payload'] -and $state.payload -match '^payload-[a-f0-9]{32}$') {
            $LibDir = [IO.Path]::Combine($ProgramDataDir, 'EvoDevo', $state.payload, 'LibreHardwareMonitor')
        }
    }
}
if (-not $Out) { $Out = [System.IO.Path]::Combine($ProgramDataDir, 'EvoDevo', 'sensors.json') }

$Format = 'evodevo-sensors-v1'
$LibraryName = 'LibreHardwareMonitorLib 0.9.6'
$PinnedLibSha256 = '6ebc194316536ba61af5be24508ad9fcbb2ecc685e716c12e787c79530f66bf0'
$PackageNames = @('CPU Package', 'Core (Tctl/Tdie)', 'Core (Tctl)', 'Core (Tdie)')
$CorePattern = '^((CPU|P|E)[ -])?Core #\d+$|^CCD ?\d+ \(Tdie\)$'
$Invariant = [System.Globalization.CultureInfo]::InvariantCulture

function ConvertTo-JsonString([object]$Text) {
    if ($null -eq $Text) { return 'null' }
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append('"')
    foreach ($ch in ([string]$Text).ToCharArray()) {
        $code = [int]$ch
        if ($ch -eq '"') { [void]$builder.Append('\"') }
        elseif ($ch -eq '\') { [void]$builder.Append('\\') }
        elseif ($code -lt 32 -or $code -gt 126) { [void]$builder.Append(('\u{0:x4}' -f $code)) }
        else { [void]$builder.Append($ch) }
    }
    [void]$builder.Append('"')
    return $builder.ToString()
}

function ConvertTo-JsonNumber([object]$Value) {
    if ($null -eq $Value) { return 'null' }
    $number = [double]$Value
    if ([double]::IsNaN($number) -or [double]::IsInfinity($number)) { return 'null' }
    return $number.ToString('0.0##', $Invariant)
}

function Select-Reading([object[]]$Sensors) {
    # $Sensors: objects with Name and Value (CPU temperature sensors only).
    $package = $null
    foreach ($name in $PackageNames) {
        foreach ($sensor in $Sensors) {
            if ($null -eq $package -and $sensor.Name -eq $name -and $null -ne $sensor.Value) { $package = $sensor }
        }
    }
    $hottest = $null
    foreach ($sensor in $Sensors) {
        if ($null -eq $sensor.Value -or -not ($sensor.Name -match $CorePattern)) { continue }
        if ([double]::IsNaN([double]$sensor.Value)) { continue }
        if ($null -eq $hottest -or [double]$sensor.Value -gt [double]$hottest.Value) { $hottest = $sensor }
    }
    return @{ Package = $package; Hottest = $hottest }
}

function Get-Timestamp {
    $ms = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    return (([double]$ms) / 1000.0).ToString('0.000', $Invariant)
}

function Write-Sensors([string]$Status, $Reading, [string]$Cpu, [string]$Reason) {
    $package = $null; $packageName = $null; $core = $null; $coreName = $null
    if ($null -ne $Reading) {
        if ($null -ne $Reading.Package) { $package = $Reading.Package.Value; $packageName = $Reading.Package.Name }
        if ($null -ne $Reading.Hottest) { $core = $Reading.Hottest.Value; $coreName = $Reading.Hottest.Name }
    }
    $fields = @(
        ('"format": ' + (ConvertTo-JsonString $Format)),
        ('"status": ' + (ConvertTo-JsonString $Status)),
        ('"ts": ' + (Get-Timestamp)),
        ('"time": ' + (ConvertTo-JsonString ([DateTimeOffset]::Now.ToString('yyyy-MM-ddTHH:mm:sszzz', $Invariant)))),
        ('"package_c": ' + (ConvertTo-JsonNumber $package)),
        ('"package_sensor": ' + (ConvertTo-JsonString $packageName)),
        ('"hottest_core_c": ' + (ConvertTo-JsonNumber $core)),
        ('"hottest_core_sensor": ' + (ConvertTo-JsonString $coreName)),
        ('"cpu": ' + (ConvertTo-JsonString $Cpu)),
        ('"reason": ' + (ConvertTo-JsonString $Reason)),
        ('"library": ' + (ConvertTo-JsonString $LibraryName)),
        ('"interval_s": ' + (ConvertTo-JsonNumber $IntervalS)),
        ('"pid": ' + $PID)
    )
    $text = "{`n  " + ($fields -join ",`n  ") + "`n}`n"
    $directory = Split-Path -Parent $Out
    if ($directory -and -not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Force -Path $directory | Out-Null
    }
    $temporary = "$Out.$([Guid]::NewGuid().ToString('N')).tmp"
    [System.IO.File]::WriteAllText($temporary, $text, (New-Object System.Text.UTF8Encoding($false)))
    for ($attempt = 1; $attempt -le 10; $attempt++) {
        try {
            Move-Item -LiteralPath $temporary -Destination $Out -Force
            return
        } catch {
            # A reader has the file open; try again shortly.
            if ($attempt -eq 10) { Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue; throw }
            Start-Sleep -Milliseconds 200
        }
    }
}

function Test-AdminOnlyFolder([string]$Path) {
    # F8b (B3): this script runs as SYSTEM. It loads code from $Path only when nobody but Administrators,
    # SYSTEM and TrustedInstaller may write there; otherwise any user could plant a DLL for SYSTEM to load.
    $trusted = @('S-1-5-32-544', 'S-1-5-18', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')
    $writeMask = 2 -bor 4 -bor 256 -bor 65536 -bor 262144 -bor 524288  # create/append/attributes/delete/ACL/owner
    foreach ($rule in (Get-Acl -LiteralPath $Path).Access) {
        if ($rule.AccessControlType -ne 'Allow') { continue }
        if (($rule.PropagationFlags -band [System.Security.AccessControl.PropagationFlags]::InheritOnly) -ne 0) { continue }
        if (([int]$rule.FileSystemRights -band $writeMask) -eq 0) { continue }
        try { $sid = $rule.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value }
        catch { $sid = [string]$rule.IdentityReference }
        if ($trusted -notcontains $sid) {
            throw "$Path is writable by $($rule.IdentityReference); refusing to load code from it as SYSTEM (run install.ps1 again)"
        }
    }
}

function Open-Library {
    $dll = [System.IO.Path]::Combine($LibDir, 'LibreHardwareMonitorLib.dll')
    if (-not (Test-Path -LiteralPath $dll)) {
        throw "LibreHardwareMonitorLib.dll not found in $LibDir (see WINDOWS_SETUP.md section 9)"
    }
    if ($env:OS -eq 'Windows_NT') { Test-AdminOnlyFolder $LibDir }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $dll).Hash.ToLowerInvariant()
    if ($hash -ne $PinnedLibSha256) {
        throw "LibreHardwareMonitorLib.dll sha256 mismatch: $hash, pinned $PinnedLibSha256"
    }
    $resolveDir = $LibDir
    $allowlist = [IO.Path]::Combine($resolveDir, 'dependencies.json')
    $allowed = if (Test-Path -LiteralPath $allowlist) {
        @(Get-Content -LiteralPath $allowlist -Raw | ConvertFrom-Json)
    } else {
        @()  # manual use: regular assembly lookup still applies
    }
    [System.AppDomain]::CurrentDomain.add_AssemblyResolve({
        param($source, $eventArgs)
        $name = (New-Object System.Reflection.AssemblyName($eventArgs.Name)).Name
        if ($allowed -notcontains ($name + '.dll')) { return $null }
        $candidate = [System.IO.Path]::Combine($resolveDir, $name + '.dll')
        if (Test-Path -LiteralPath $candidate) { return [System.Reflection.Assembly]::LoadFrom($candidate) }
        return $null
    }.GetNewClosure())
    Add-Type -Path $dll
    $computer = New-Object LibreHardwareMonitor.Hardware.Computer
    $computer.IsCpuEnabled = $true
    $computer.Open()
    return $computer
}

function Read-Library($Computer) {
    $sensors = @()
    $cpu = $null
    foreach ($hardware in $Computer.Hardware) {
        if ($hardware.HardwareType.ToString() -ne 'Cpu') { continue }
        $hardware.Update()
        if ($null -eq $cpu) { $cpu = $hardware.Name }
        foreach ($sensor in $hardware.Sensors) {
            if ($sensor.SensorType.ToString() -eq 'Temperature') {
                $value = $null
                if ($null -ne $sensor.Value) { $value = [double]$sensor.Value }
                $sensors += New-Object PSObject -Property @{ Name = $sensor.Name; Value = $value }
            }
        }
    }
    return @{ Sensors = $sensors; Cpu = $cpu }
}

function Read-Fake {
    $items = Get-Content -Raw -LiteralPath $FakeSensors | ConvertFrom-Json
    $sensors = @()
    foreach ($item in @($items)) {
        $sensors += New-Object PSObject -Property @{ Name = [string]$item.Name; Value = $item.Value }
    }
    return @{ Sensors = $sensors; Cpu = 'fake CPU (test)' }
}

# One bridge per machine.
$mutex = $null
if (-not $FakeSensors) {
    $created = $false
    $mutex = New-Object System.Threading.Mutex($true, 'Global\EvoDevoSensors', [ref]$created)
    if (-not $created) {
        Write-Output 'evodevo_sensors: another bridge is already running; exiting'
        exit 0
    }
}

$computer = $null
$openError = $null
$tick = 0
while ($true) {
    try {
        if ($FakeSensors) {
            $data = Read-Fake
        } else {
            if ($null -eq $computer -and ($tick % 12) -eq 0) {
                try { $computer = Open-Library; $openError = $null }
                catch { $computer = $null; $openError = $_.Exception.Message }
            }
            if ($null -eq $computer) { throw $openError }
            $data = Read-Library $computer
        }
        $reading = Select-Reading $data.Sensors
        if ($null -eq $reading.Package -and $null -eq $reading.Hottest) {
            Write-Sensors 'unavailable' $null $data.Cpu 'no CPU temperature sensor reported (PawnIO driver missing or blocked, or CPU unsupported)'
        } else {
            Write-Sensors 'ok' $reading $data.Cpu $null
        }
    } catch {
        $message = $_.Exception.Message
        if (-not $message) { $message = [string]$_ }
        try { Write-Sensors 'unavailable' $null $null $message } catch { Write-Output "evodevo_sensors: cannot write ${Out}: $($_.Exception.Message)" }
    }
    if ($Once) { break }
    $tick++
    Start-Sleep -Milliseconds ([int]($IntervalS * 1000))
}
if ($null -ne $computer) { try { $computer.Close() } catch { } }
if ($null -ne $mutex) { $mutex.ReleaseMutex() }
