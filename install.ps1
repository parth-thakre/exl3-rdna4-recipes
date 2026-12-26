# One-line Windows 11 (WSL2) installer for RDNA4 Lab.
# Checks GPU, RAM, Windows commit memory, disk space, .wslconfig, and WSL2/Ubuntu,
# then clones ~/exl3-rdna4-recipes inside Ubuntu and runs setup/setup_wsl2.sh and serve/run_wsl2.sh.
#
#   irm https://raw.githubusercontent.com/parth-thakre/rdna4-lab/main/install.ps1 | iex
#   $env:MODEL = "glimmer"; irm https://raw.githubusercontent.com/parth-thakre/rdna4-lab/main/install.ps1 | iex
#   $env:MODEL = "inkling"; irm https://raw.githubusercontent.com/parth-thakre/rdna4-lab/main/install.ps1 | iex
#   $env:DISTRO = "Ubuntu-24.04"; $env:NO_START = "1"; irm https://raw.githubusercontent.com/parth-thakre/rdna4-lab/main/install.ps1 | iex
#
# Environment variables:
#   MODEL     qwen38 (default), glimmer (3.0 bpw; alias: glimmer30), or inkling
#   DISTRO    WSL distro name (default: existing Ubuntu-24.04, Ubuntu-22.04, or Ubuntu 22.04/24.04 "Ubuntu", else Ubuntu-24.04)
#   NO_START  set to "1" to run setup without starting TabbyAPI afterwards
#
# Everything runs inside a single scriptblock so a truncated download runs nothing
# and invoking via `irm ... | iex` does not pollute your session or close your terminal.

& {
    $ErrorActionPreference = 'Continue'
    $scriptUrl = 'https://raw.githubusercontent.com/parth-thakre/rdna4-lab/main/install.ps1'
    $isScriptFile = (Test-Path Variable:PSCommandPath) -and (-not [string]::IsNullOrEmpty($PSCommandPath))

    function Write-Step {
        param([string]$Text)
        Write-Host "`n==> $Text" -ForegroundColor Cyan
    }

    function Write-Info {
        param([string]$Text)
        Write-Host "    $Text"
    }

    function Write-Warn {
        param([string]$Text)
        Write-Host "warning: $Text" -ForegroundColor Yellow
    }

    function Stop-Install {
        param([string]$Message = '', [int]$Code = 1)
        if (-not [string]::IsNullOrEmpty($Message)) {
            Write-Host "install.ps1: $Message" -ForegroundColor Red
        }
        throw (New-Object System.OperationCanceledException "__EXL3_STOP__:$Code")
    }

    function Test-Interactive {
        try {
            return (-not [Console]::IsInputRedirected) -and ($Host.Name -ne 'ServerRemoteHost')
        } catch {
            return $false
        }
    }

    function Confirm-YesNo {
        param(
            [string]$Prompt,
            [bool]$DefaultYes = $false,
            [bool]$NonInteractiveDefault = $false
        )
        if (-not (Test-Interactive)) {
            return $NonInteractiveDefault
        }
        $hint = if ($DefaultYes) { '[Y/n]' } else { '[y/N]' }
        try {
            $ans = Read-Host "$Prompt $hint"
        } catch {
            return $NonInteractiveDefault
        }
        if ($null -eq $ans) {
            return $DefaultYes
        }
        $trimmed = $ans.Trim()
        if ($trimmed.Length -eq 0) {
            return $DefaultYes
        }
        return ($trimmed -match '^(y|yes)$')
    }

    function Get-RerunCommand {
        param(
            [string]$ModelName,
            [string]$DistroName,
            [bool]$ExplicitDistro,
            [bool]$NoStartFlag
        )
        $parts = New-Object System.Collections.Generic.List[string]
        if ($ModelName -cne 'qwen38') {
            $parts.Add("`$env:MODEL = `"$ModelName`"")
        }
        if ($ExplicitDistro) {
            $parts.Add("`$env:DISTRO = `"$DistroName`"")
        }
        if ($NoStartFlag) {
            $parts.Add('$env:NO_START = "1"')
        }
        $parts.Add("irm $scriptUrl | iex")
        return ($parts -join '; ')
    }

    function Get-WslLines {
        param([string]$WslExe, [string[]]$Arguments)
        $global:LASTEXITCODE = 1
        $raw = & $WslExe @Arguments 2>$null
        $rc = if ($null -ne $global:LASTEXITCODE) { [int]$global:LASTEXITCODE } else { 1 }
        $lines = New-Object System.Collections.Generic.List[string]
        foreach ($item in @($raw)) {
            if ($null -eq $item) { continue }
            $clean = ($item.ToString() -replace '[\x00\uFEFF\r]', '').Trim()
            if ($clean.Length -gt 0) {
                $lines.Add($clean)
            }
        }
        return @{ ExitCode = $rc; Lines = $lines.ToArray() }
    }

    function New-WslBashArgs {
        param(
            [string]$DistroName,
            [string]$ScriptText,
            [string[]]$ScriptArgs = @(),
            [switch]$AsRoot
        )
        $lf = $ScriptText -replace "`r`n", "`n"
        $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($lf))
        $list = New-Object System.Collections.Generic.List[string]
        $list.Add('-d')
        $list.Add($DistroName)
        if ($AsRoot) {
            $list.Add('-u')
            $list.Add('root')
        }
        # Use --exec so wsl.exe execs /bin/bash directly without an extra default-shell pass
        # that would prematurely expand $1/$b. Zero double quotes or backslashes so Windows
        # PowerShell 5.1 and 7+ pass argv verbatim, while stdin stays attached to the live TTY.
        $list.Add('--exec')
        $list.Add('/bin/bash')
        $list.Add('-lc')
        $list.Add('b=$1; shift; source <(base64 -d <<<$b)')
        $list.Add('exl3-install')
        $list.Add($b64)
        foreach ($arg in $ScriptArgs) {
            $list.Add($arg)
        }
        return ,$list.ToArray()
    }

    function Invoke-WslBashCapture {
        param(
            [string]$WslExe,
            [string]$DistroName,
            [string]$ScriptText,
            [string[]]$ScriptArgs = @(),
            [switch]$AsRoot
        )
        $argArray = New-WslBashArgs -DistroName $DistroName -ScriptText $ScriptText -ScriptArgs $ScriptArgs -AsRoot:$AsRoot
        $global:LASTEXITCODE = 1
        $out = & $WslExe @argArray 2>$null
        $rc = if ($null -ne $global:LASTEXITCODE) { [int]$global:LASTEXITCODE } else { 1 }
        $lines = New-Object System.Collections.Generic.List[string]
        foreach ($item in @($out)) {
            if ($null -eq $item) { continue }
            $lines.Add(($item.ToString() -replace '[\x00\uFEFF\r]', ''))
        }
        return @{ ExitCode = $rc; Lines = $lines.ToArray() }
    }

    function Invoke-WslBashInteractive {
        param(
            [string]$WslExe,
            [string]$DistroName,
            [string]$ScriptText,
            [string[]]$ScriptArgs = @(),
            [switch]$AsRoot,
            [ref]$ExitCode
        )
        # Emit nothing to PowerShell's pipeline so wsl.exe inherits the live Windows console TTY
        # directly (stdout, stderr, and stdin for interactive sudo prompts and streaming logs).
        $argArray = New-WslBashArgs -DistroName $DistroName -ScriptText $ScriptText -ScriptArgs $ScriptArgs -AsRoot:$AsRoot
        $global:LASTEXITCODE = 1
        & $WslExe @argArray
        $rc = if ($null -ne $global:LASTEXITCODE) { [int]$global:LASTEXITCODE } else { 1 }
        if ($null -ne $ExitCode) {
            $ExitCode.Value = $rc
        }
    }

    $hadWslUtf8 = Test-Path Env:WSL_UTF8
    $prevWslUtf8 = $env:WSL_UTF8
    $exitCode = 0

    try {
        $env:WSL_UTF8 = '1'

        $isWin = ($env:OS -eq 'Windows_NT') -or ([System.Environment]::OSVersion.Platform -eq [System.PlatformID]::Win32NT)
        if (-not $isWin) {
            Stop-Install 'install.ps1 is for Windows 11 (WSL2). On Linux, use install.sh instead.'
        }

        # --- Validate environment overrides ---
        $rawModel = if ($null -ne $env:MODEL) { $env:MODEL.Trim() } else { '' }
        $model = if ([string]::IsNullOrEmpty($rawModel)) { 'qwen38' } else { $rawModel }
        $validModels = @('qwen38', 'glimmer', 'glimmer30', 'inkling')
        if (-not ($validModels -ccontains $model)) {
            if ($model -eq 'qwen4') {
                Stop-Install "MODEL='qwen4' is not supported on Windows WSL2 (Qwen4's CPU-split MoE RAM conflicts with Windows' 1:1 GPU commit charge). Use qwen38, glimmer (or glimmer30), or inkling."
            }
            if ($model -eq 'nemochonk') {
                Stop-Install "MODEL='nemochonk' is not supported on Windows WSL2 (it needs about 25 GB of RAM for itself, and WSL2 gets at most about 20 GB of 32). Use glimmer (or glimmer30), qwen38, or inkling."
            }
            Stop-Install "MODEL must be qwen38, glimmer, glimmer30, or inkling (got '$model')."
        }

        $rawDistro = if ($null -ne $env:DISTRO) { $env:DISTRO.Trim() } else { '' }
        $explicitDistro = -not [string]::IsNullOrEmpty($rawDistro)
        if ($explicitDistro -and ($rawDistro -cnotmatch '^[A-Za-z0-9._-]+$')) {
            Stop-Install "DISTRO '$rawDistro' is invalid (allowed characters: A-Z, a-z, 0-9, '.', '_', '-')."
        }

        $rawNoStart = if ($null -ne $env:NO_START) { $env:NO_START.Trim() } else { '' }
        if ($rawNoStart -ne '' -and $rawNoStart -ne '0' -and $rawNoStart -ne '1') {
            Stop-Install "NO_START must be 0 or 1 (got '$rawNoStart')."
        }
        $noStart = ($rawNoStart -eq '1')

        # --- Inspect WSL state before booting any distro ---
        $wslCmd = Get-Command wsl.exe -ErrorAction SilentlyContinue
        $wslExe = if ($null -ne $wslCmd) { $wslCmd.Source } else { $null }
        $installedDistros = @()
        $runningBefore = @()
        $distroVersions = @{}

        if ($null -ne $wslExe) {
            $qRes = Get-WslLines -WslExe $wslExe -Arguments @('--list', '--quiet')
            if ($qRes.ExitCode -eq 0) {
                $installedDistros = @($qRes.Lines | Where-Object { $_ -cmatch '^[A-Za-z0-9._-]+$' })
            }
            $rRes = Get-WslLines -WslExe $wslExe -Arguments @('--list', '--running', '--quiet')
            if ($rRes.ExitCode -eq 0) {
                $runningBefore = @($rRes.Lines | Where-Object { $_ -cmatch '^[A-Za-z0-9._-]+$' })
            }
            if ($installedDistros.Count -gt 0) {
                $vRes = Get-WslLines -WslExe $wslExe -Arguments @('--list', '--verbose')
                if ($vRes.ExitCode -eq 0) {
                    foreach ($name in $installedDistros) {
                        $pat = '^\*?\s*' + [regex]::Escape($name) + '\s+.*\s+([12])\s*$'
                        foreach ($line in $vRes.Lines) {
                            if ($line -match $pat) {
                                $distroVersions[$name] = [int]$Matches[1]
                                break
                            }
                        }
                    }
                }
            }
        }

        # --- Windows preflight checks ---
        Write-Step "Windows 11 preflight (MODEL=$model)"

        # 1. GPU check (warn only, never hard-fail)
        $gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue)
        $rdna4Gpus = @($gpus | Where-Object {
            ($_.Name -match 'RX\s*9070|Radeon.*9070|RDNA\s*4|Navi\s*48') -or
            ($_.PNPDeviceID -match 'VEN_1002&DEV_7550')
        })
        if ($rdna4Gpus.Count -gt 0) {
            foreach ($gpu in $rdna4Gpus) {
                $drv = if ($gpu.DriverVersion) { " (driver $($gpu.DriverVersion))" } else { '' }
                Write-Info "GPU: $($gpu.Name)$drv"
            }
        } else {
            $foundNames = @($gpus | ForEach-Object { $_.Name } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }) -join ', '
            if ([string]::IsNullOrEmpty($foundNames)) { $foundNames = 'none detected' }
            Write-Warn "No AMD Radeon RX 9070 / RDNA4 GPU detected via Win32_VideoController (found: $foundNames)."
            Write-Warn 'Continuing anyway in case of custom driver naming. This recipe targets 16 GB RX 9070 / 9070 XT (gfx1201).'
        }

        # 2. Physical RAM & Windows commit check (Win32_OperatingSystem reports KiB)
        $os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
        $ramGb = 32
        $needFreeCommit = if ($model -ceq 'qwen38') { 22 } else { 24 }
        if ($null -ne $os) {
            $ramVisibleGb = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
            $ramGb = [int][math]::Ceiling($os.TotalVisibleMemorySize / 1MB)
            $commitLimitGb = [int][math]::Floor($os.TotalVirtualMemorySize / 1MB)
            $commitFreeGb = [int][math]::Floor($os.FreeVirtualMemory / 1MB)
            Write-Info "Host RAM: $ramVisibleGb GiB (~$ramGb GB)"
            Write-Info "Windows commit (RAM + page files): $commitLimitGb GB total, $commitFreeGb GB free"
            if ($ramGb -lt 28) {
                Write-Warn "WSL2 setup is verified on 32 GB host RAM (detected ~$ramGb GB). A large custom page file is essential."
            }
            if ($commitLimitGb -lt 60 -or $commitFreeGb -lt $needFreeCommit) {
                if ($commitFreeGb -lt $needFreeCommit) {
                    Write-Warn "Only $commitFreeGb GB of Windows commit is free; serving $model needs at least $needFreeCommit GB free (and aim for >= 60 GB total)."
                } else {
                    Write-Warn "Windows commit limit is $commitLimitGb GB (aim for at least 60 GB total for comfortable headroom)."
                }
                Write-Warn 'Windows reserves 1 GB of host commit per GB of GPU allocation. Set a custom page file (not System managed) so RAM + page files >= 60 GB:'
                Write-Warn '  Advanced system settings > Performance > Advanced > Virtual memory'
            }
        } else {
            Write-Warn 'Could not query Win32_OperatingSystem for RAM and Windows commit memory.'
        }

        # 3. %UserProfile%\.wslconfig check (before starting any WSL VM)
        $recWslMemGb = [math]::Max(16, [math]::Min(20, [int][math]::Floor($ramGb * 0.625)))
        $wslConfigPath = Join-Path $env:USERPROFILE '.wslconfig'
        $recWslConfig = @(
            '[wsl2]'
            "memory=${recWslMemGb}GB"
            'swap=16GB'
            ''
            '[experimental]'
            'autoMemoryReclaim=dropCache'
        ) -join "`r`n"
        $recWslConfig += "`r`n"
        $wslConfigChanged = $false

        if (-not (Test-Path -LiteralPath $wslConfigPath)) {
            Write-Info "No $wslConfigPath found. Recommended config for ~$ramGb GB host RAM:"
            Write-Host ''
            Write-Host ($recWslConfig.TrimEnd()) -ForegroundColor Gray
            Write-Host ''
            if (Confirm-YesNo -Prompt "Write $wslConfigPath with these settings now?" -DefaultYes $true -NonInteractiveDefault $false) {
                $fs = $null
                try {
                    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
                    $bytes = $utf8NoBom.GetBytes($recWslConfig)
                    $fs = [System.IO.File]::Open(
                        $wslConfigPath,
                        [System.IO.FileMode]::CreateNew,
                        [System.IO.FileAccess]::Write,
                        [System.IO.FileShare]::None
                    )
                    $fs.Write($bytes, 0, $bytes.Length)
                    $fs.Flush()
                    Write-Info "Wrote $wslConfigPath"
                    $wslConfigChanged = $true
                } catch [System.IO.IOException] {
                    if (Test-Path -LiteralPath $wslConfigPath) {
                        Write-Warn "$wslConfigPath already exists (created concurrently); left untouched."
                    } else {
                        Write-Warn "Could not write ${wslConfigPath}: $($_.Exception.Message)"
                    }
                } catch {
                    Write-Warn "Could not write ${wslConfigPath}: $($_.Exception.Message)"
                } finally {
                    if ($null -ne $fs) {
                        $fs.Dispose()
                    }
                }
            } else {
                Write-Warn "Skipped writing $wslConfigPath. Without memory/swap/autoMemoryReclaim limits, WSL2 can exhaust Windows commit (docs/wsl2.md)."
            }
        } else {
            $existingCfg = Get-Content -LiteralPath $wslConfigPath -Raw -ErrorAction SilentlyContinue
            $cfgNotes = New-Object System.Collections.Generic.List[string]
            if ($null -eq $existingCfg) { $existingCfg = '' }
            if ($existingCfg -match '(?im)^\s*memory\s*=\s*(\d+)\s*(GB|G|MB|M)\b') {
                $val = [int]$Matches[1]
                $unit = $Matches[2].ToUpperInvariant()
                $cfgMemGb = if ($unit -eq 'MB' -or $unit -eq 'M') { [int][math]::Floor($val / 1024) } else { $val }
                if ($cfgMemGb -lt 14) {
                    $cfgNotes.Add("memory is ${cfgMemGb}GB (recommended ${recWslMemGb}GB; >= 16GB)")
                }
            } else {
                $cfgNotes.Add("no memory= entry (recommended memory=${recWslMemGb}GB)")
            }
            if ($existingCfg -notmatch '(?im)^\s*swap\s*=') {
                $cfgNotes.Add('no swap= entry (recommended swap=16GB)')
            }
            if ($existingCfg -notmatch '(?im)^\s*autoMemoryReclaim\s*=') {
                $cfgNotes.Add('no autoMemoryReclaim= entry (recommended autoMemoryReclaim=dropCache under [experimental])')
            }
            if ($cfgNotes.Count -gt 0) {
                Write-Warn "Existing $wslConfigPath left untouched, but review: $($cfgNotes -join '; ')."
            } else {
                Write-Info "Existing $wslConfigPath looks good (left untouched)."
            }
        }

        # --- Resolve target Ubuntu distro ---
        $distro = $null
        if ($explicitDistro) {
            $distro = $rawDistro
        } elseif ($installedDistros -ccontains 'Ubuntu-24.04') {
            $distro = 'Ubuntu-24.04'
        } elseif ($installedDistros -ccontains 'Ubuntu-22.04') {
            $distro = 'Ubuntu-22.04'
        } elseif (($null -ne $wslExe) -and ($installedDistros -ccontains 'Ubuntu')) {
            $osProbe = @'
os_id=$(. /etc/os-release 2>/dev/null && printf '%s %s' "${ID:-}" "${VERSION_ID:-}" || true)
printf '__EXL3__os_id=%s\n' "$os_id"
'@
            $probeRes = Invoke-WslBashCapture -WslExe $wslExe -DistroName 'Ubuntu' -ScriptText $osProbe
            if ($probeRes.ExitCode -eq 0) {
                foreach ($line in $probeRes.Lines) {
                    if ($line -match '^__EXL3__os_id=(ubuntu (22\.04|24\.04))$') {
                        $distro = 'Ubuntu'
                        break
                    }
                }
            }
        }
        if ([string]::IsNullOrEmpty($distro)) {
            $distro = 'Ubuntu-24.04'
        }
        if ($distro -cnotmatch '^[A-Za-z0-9._-]+$') {
            Stop-Install "Resolved distro name '$distro' failed validation."
        }

        $rerunCmd = Get-RerunCommand -ModelName $model -DistroName $distro -ExplicitDistro $explicitDistro -NoStartFlag $noStart

        # 4. Free disk space on the drive holding $distro (or C: if not installed yet)
        $driveLetter = if ($env:SystemDrive -and $env:SystemDrive.Length -ge 1) { $env:SystemDrive.Substring(0, 1).ToUpperInvariant() } else { 'C' }
        try {
            $lxssPath = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'
            if (Test-Path -LiteralPath $lxssPath) {
                $entry = Get-ChildItem -LiteralPath $lxssPath -ErrorAction SilentlyContinue |
                    Get-ItemProperty -ErrorAction SilentlyContinue |
                    Where-Object { $_.DistributionName -eq $distro } |
                    Select-Object -First 1
                if ($null -ne $entry -and -not [string]::IsNullOrEmpty($entry.BasePath)) {
                    $bp = $entry.BasePath -replace '^\\\\\?\\', ''
                    if ($bp -match '^([A-Za-z]):') {
                        $driveLetter = $Matches[1].ToUpperInvariant()
                    }
                }
            }
        } catch { }
        try {
            $psDrive = Get-PSDrive -Name $driveLetter -ErrorAction Stop
            $freeDiskGb = [int][math]::Floor($psDrive.Free / 1GB)
            Write-Info "Windows drive ${driveLetter}: $freeDiskGb GB free"
            if ($freeDiskGb -lt 60) {
                Write-Warn "Only $freeDiskGb GB free on ${driveLetter}:; a first install of $model takes about 60 GB."
            }
        } catch {
            Write-Warn "Could not check free disk space on ${driveLetter}:."
        }

        # --- Check WSL2 and Ubuntu distro installation ---
        Write-Step "Checking WSL2 distro ($distro)"

        $distroInstalled = ($null -ne $wslExe) -and ($installedDistros -ccontains $distro)
        if (-not $distroInstalled) {
            if ($null -eq $wslExe) {
                Write-Warn 'wsl.exe was not found on this system.'
                Write-Host ''
                Write-Host 'Install Windows Subsystem for Linux (WSL2) first:' -ForegroundColor Green
                Write-Host '  1. Update Windows 11 via Windows Update, then install WSL from the Microsoft Store:'
                Write-Host '     https://aka.ms/wslinstall' -ForegroundColor Cyan
                Write-Host '     Or enable "Windows Subsystem for Linux" and "Virtual Machine Platform" in Windows Features:'
                Write-Host '     OptionalFeatures.exe' -ForegroundColor Cyan
                Write-Host '  2. Reboot Windows if prompted.'
                Write-Host "  3. Install $distro (for example from the Microsoft Store), open it from the Start Menu to create your Linux user, then re-run:"
                Write-Host "     $rerunCmd" -ForegroundColor Cyan
                Stop-Install 'wsl.exe is not available on this system.' -Code 1
            }

            $isAdmin = $false
            try {
                $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
                $principal = New-Object Security.Principal.WindowsPrincipal($identity)
                $isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
            } catch {
                $isAdmin = $false
            }

            Write-Info "WSL distro '$distro' is not installed yet."

            if ($isAdmin) {
                Write-Step "Installing WSL2 + $distro (no automatic reboot)"
                $wslHelpRes = Get-WslLines -WslExe $wslExe -Arguments @('--help')
                $installArgs = @('--install', '-d', $distro)
                if (($wslHelpRes.Lines -join "`n") -match '(?i)--no-launch\b') {
                    $installArgs += '--no-launch'
                }
                $installLines = New-Object System.Collections.Generic.List[string]
                $global:LASTEXITCODE = 1
                & $wslExe @installArgs 2>&1 | ForEach-Object {
                    if ($null -eq $_) { return }
                    $clean = ($_.ToString() -replace '[\x00\uFEFF\r]', '')
                    if (-not [string]::IsNullOrWhiteSpace($clean)) {
                        Write-Host $clean
                        $installLines.Add($clean)
                    }
                }
                $installRc = if ($null -ne $global:LASTEXITCODE) { [int]$global:LASTEXITCODE } else { 1 }
                $installOutput = ($installLines -join "`n")
                $rebootExitCodes = @(
                    3010,         # ERROR_SUCCESS_REBOOT_REQUIRED (0x00000BC2)
                    -2147021886,  # HRESULT_FROM_WIN32(ERROR_SUCCESS_REBOOT_REQUIRED) (0x80070BC2)
                    1641          # ERROR_SUCCESS_REBOOT_INITIATED (0x00000669)
                )
                $hasExplicitRebootCode = ($rebootExitCodes -contains $installRc) -or (
                    $installOutput -match '(?i)\b(ERROR_SUCCESS_REBOOT_REQUIRED|WSL_E_REBOOT_REQUIRED|0x80070bc2)\b'
                )
                $hasRebootSuccessText = (
                    $installOutput -match '(?i)(changes will not be effective until the system is rebooted|requested operation is successful.*reboot)'
                ) -and (
                    $installOutput -notmatch '(?i)(no distribution|not found|failed to|could not|unable to|invalid command line)'
                )
                $isRebootRequired = $hasExplicitRebootCode -or $hasRebootSuccessText

                if ($installRc -ne 0 -and (-not $isRebootRequired)) {
                    Write-Host ''
                    Write-Warn "wsl --install -d $distro failed (exit code $installRc) - this is not a reboot-required status."
                    Write-Info 'Check the error output above. Common causes:'
                    Write-Info "  - Unknown distro name (run 'wsl --list --online' to see available names)."
                    Write-Info '  - Network, proxy, or Microsoft Store download failure.'
                    Write-Info '  - Hardware virtualization disabled in BIOS or Windows features unavailable.'
                    Stop-Install "wsl --install -d $distro failed with exit code $installRc." -Code $installRc
                }

                if ($isRebootRequired) {
                    Write-Info "WSL enabled required Windows features and requested a reboot (exit code $installRc)."
                }
                Write-Host ''
                Write-Host 'Next steps:' -ForegroundColor Green
                Write-Host '  1. Reboot Windows if WSL prompted for a restart.'
                Write-Host "  2. Open $distro from the Start Menu and finish creating your Linux username and password."
                Write-Host '  3. Re-run this exact command in PowerShell:'
                Write-Host "     $rerunCmd" -ForegroundColor Cyan
                Stop-Install -Code 0
            } else {
                Write-Host ''
                Write-Host "Install WSL2 and $distro from an Administrator PowerShell (no forced reboot):" -ForegroundColor Green
                Write-Host "  Start-Process powershell -Verb RunAs -ArgumentList '-NoExit', '-Command', 'wsl --install -d $distro'" -ForegroundColor Cyan
                Write-Host ''
                Write-Host 'Then:' -ForegroundColor Green
                Write-Host '  1. Reboot Windows if WSL prompts for a restart.'
                Write-Host "  2. Open $distro from the Start Menu and finish creating your Linux username and password."
                Write-Host '  3. Re-run this exact command in PowerShell:'
                Write-Host "     $rerunCmd" -ForegroundColor Cyan
                Stop-Install -Code 0
            }
        }

        if ($distroVersions.ContainsKey($distro) -and $distroVersions[$distro] -ne 2) {
            Stop-Install "WSL distro '$distro' is WSL $($distroVersions[$distro]); GPU passthrough (/dev/dxg) requires WSL 2. Run: wsl --set-version $distro 2"
        }

        # Probe inside Ubuntu (OS version, default user, /dev/dxg, systemd, /etc/wsl.conf)
        $probeScript = @'
set -eu
os_id=$(. /etc/os-release 2>/dev/null && printf '%s %s' "${ID:-unknown}" "${VERSION_ID:-}" || printf 'unknown')
has_dxg=0
if [ -e /dev/dxg ] && [ -e /usr/lib/wsl/lib/libdxcore.so ]; then
    has_dxg=1
fi
systemd_active=0
if [ -d /run/systemd/system ]; then
    systemd_active=1
fi
wsl_conf_systemd=0
if [ -f /etc/wsl.conf ]; then
    if command -v python3 >/dev/null 2>&1; then
        wsl_conf_systemd=$(python3 - <<'PY'
import pathlib, re
sec = ""
ok = False
for raw in pathlib.Path("/etc/wsl.conf").read_text(encoding="utf-8-sig", errors="replace").splitlines():
    line = raw.split("#", 1)[0].split(";", 1)[0].strip()
    if not line:
        continue
    m = re.match(r"^\[([^\]]+)\]$", line)
    if m:
        sec = m.group(1).strip().lower()
        continue
    if sec == "boot" and "=" in line:
        k, v = line.split("=", 1)
        if k.strip().lower() == "systemd":
            ok = (v.strip().lower() == "true")
print("1" if ok else "0")
PY
        )
    else
        wsl_conf_systemd=$(awk '
            NR == 1 { sub(/^\357\273\277/, "") }
            { sub(/\r$/, ""); sub(/[#;].*/, ""); gsub(/^[ \t]+|[ \t]+$/, "") }
            /^\[.*\]$/ { sec = tolower(substr($0, 2, length($0)-2)); gsub(/^[ \t]+|[ \t]+$/, "", sec); next }
            sec == "boot" && tolower($0) ~ /^systemd[ \t]*=/ {
                val = tolower($0); sub(/^systemd[ \t]*=[ \t]*/, "", val); gsub(/[ \t]+$/, "", val)
                ok = (val == "true") ? 1 : 0
            }
            END { print ok + 0 }
        ' /etc/wsl.conf)
    fi
fi
printf '__EXL3__os_id=%s\n' "$os_id"
printf '__EXL3__uid=%s\n' "$(id -u)"
printf '__EXL3__home=%s\n' "$HOME"
printf '__EXL3__has_dxg=%s\n' "$has_dxg"
printf '__EXL3__systemd_active=%s\n' "$systemd_active"
printf '__EXL3__wsl_conf_systemd=%s\n' "$wsl_conf_systemd"
'@
        $probe = Invoke-WslBashCapture -WslExe $wslExe -DistroName $distro -ScriptText $probeScript
        if ($probe.ExitCode -ne 0) {
            Stop-Install "Could not run commands in '$distro' (exit $($probe.ExitCode)). Open $distro from the Start Menu to finish first-run setup, or run 'wsl --update'."
        }

        $info = @{}
        foreach ($line in $probe.Lines) {
            if ($line -match '^__EXL3__([a-z_]+)=(.*)$') {
                $info[$Matches[1]] = $Matches[2]
            }
        }
        $osId = if ($info.ContainsKey('os_id')) { $info['os_id'] } else { 'unknown' }
        $uid = if ($info.ContainsKey('uid')) { $info['uid'] } else { '' }
        $linuxHome = if ($info.ContainsKey('home')) { $info['home'] } else { '' }
        $hasDxg = ($info['has_dxg'] -eq '1')
        $systemdActive = ($info['systemd_active'] -eq '1')
        $wslConfSystemd = ($info['wsl_conf_systemd'] -eq '1')

        Write-Info "Distro OS: $osId ($distro)"
        if ($osId -ne 'ubuntu 22.04' -and $osId -ne 'ubuntu 24.04') {
            Stop-Install "WSL distro '$distro' is '$osId'; setup/setup_wsl2.sh requires Ubuntu 22.04 or 24.04 (set `$env:DISTRO = 'Ubuntu-24.04')."
        }
        if ($linuxHome -match '^/mnt/[a-z](/|$)') {
            Stop-Install "Linux HOME ($linuxHome) is on a Windows mount; use a native Linux home directory."
        }
        if ($uid -eq '0') {
            Write-Warn "$distro's default user is root (Ubuntu first-run user setup may not be finished, and systemd user memory caps expect a non-root user)."
        }
        if (-not $hasDxg) {
            Write-Warn '/dev/dxg or /usr/lib/wsl/lib/libdxcore.so is missing inside WSL2. Update your Windows AMD Adrenalin driver and run "wsl --update" then "wsl --shutdown".'
        }

        # Verify /etc/wsl.conf has systemd=true and handle WSL restart safely
        $wslRestartNeeded = ($wslConfigChanged -and ($runningBefore.Count -gt 0))
        if (-not $wslConfSystemd) {
            Write-Warn "/etc/wsl.conf in $distro does not set [boot] systemd=true."
            Write-Info 'setup/setup_wsl2.sh and serve/run_wsl2.sh rely on systemd memory cgroups so unpacking ROCm and serving models do not exhaust Windows commit.'
            if (Confirm-YesNo -Prompt "Add [boot] systemd=true to /etc/wsl.conf in $distro now?" -DefaultYes $true -NonInteractiveDefault $false) {
                $setWslConfScript = @'
set -eu
if [ -f /etc/wsl.conf ]; then
    ts=$(date -u +%Y%m%dT%H%M%SZ)
    bak="/etc/wsl.conf.bak.${ts}"
    if [ -e "$bak" ]; then
        bak="/etc/wsl.conf.bak.${ts}.$$"
    fi
    cp -p /etc/wsl.conf "$bak"
    printf '__EXL3__backup=%s\n' "$bak"
fi
if command -v python3 >/dev/null 2>&1; then
    python3 - <<'PY'
import os, pathlib, re
p = pathlib.Path("/etc/wsl.conf")
content = p.read_text(encoding="utf-8-sig", errors="replace") if p.is_file() else ""
lines = content.splitlines()
out = []
sec = ""
in_boot = False
boot_found = False
systemd_set = False
for raw in lines:
    stripped = raw.split("#", 1)[0].split(";", 1)[0].strip()
    m = re.match(r"^\[([^\]]+)\]$", stripped)
    if m:
        if in_boot and not systemd_set:
            out.append("systemd=true")
            systemd_set = True
        sec = m.group(1).strip().lower()
        in_boot = (sec == "boot")
        if in_boot:
            boot_found = True
        out.append(raw)
        continue
    if in_boot and "=" in stripped:
        k, _ = stripped.split("=", 1)
        if k.strip().lower() == "systemd":
            if not systemd_set:
                out.append("systemd=true")
                systemd_set = True
            continue
    out.append(raw)
if in_boot and not systemd_set:
    out.append("systemd=true")
if not boot_found:
    if out and out[-1].strip() != "":
        out.append("")
    out.append("[boot]")
    out.append("systemd=true")
tmp = pathlib.Path(f"/etc/wsl.conf.tmp.{os.getpid()}")
tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
os.chmod(tmp, 0o644)
os.replace(tmp, p)
PY
else
    tmp="/etc/wsl.conf.tmp.$$"
    trap 'rm -f "$tmp"' EXIT
    if [ -f /etc/wsl.conf ]; then
        awk '
            NR == 1 { sub(/^\357\273\277/, "") }
            {
                sub(/\r$/, "")
                raw = $0
                stripped = raw
                sub(/[#;].*$/, "", stripped)
                gsub(/^[ \t]+|[ \t]+$/, "", stripped)
                if (stripped ~ /^\[[^]]+\]$/) {
                    if (in_boot && !systemd_set) {
                        print "systemd=true"
                        systemd_set = 1
                    }
                    sec = tolower(substr(stripped, 2, length(stripped) - 2))
                    gsub(/^[ \t]+|[ \t]+$/, "", sec)
                    in_boot = (sec == "boot")
                    if (in_boot) {
                        boot_found = 1
                    }
                    print raw
                    last_blank = 0
                    next
                }
                if (in_boot && index(stripped, "=") > 0) {
                    eq = index(stripped, "=")
                    key = tolower(substr(stripped, 1, eq - 1))
                    gsub(/^[ \t]+|[ \t]+$/, "", key)
                    if (key == "systemd") {
                        if (!systemd_set) {
                            print "systemd=true"
                            systemd_set = 1
                            last_blank = 0
                        }
                        next
                    }
                }
                print raw
                last_blank = (raw ~ /^[ \t]*$/)
            }
            END {
                if (in_boot && !systemd_set) {
                    print "systemd=true"
                    systemd_set = 1
                }
                if (!boot_found) {
                    if (NR > 0 && !last_blank) {
                        print ""
                    }
                    print "[boot]"
                    print "systemd=true"
                }
            }
        ' /etc/wsl.conf > "$tmp"
    else
        printf '[boot]\nsystemd=true\n' > "$tmp"
    fi
    chmod 0644 "$tmp"
    mv -f "$tmp" /etc/wsl.conf
fi
'@
                $upd = Invoke-WslBashCapture -WslExe $wslExe -DistroName $distro -ScriptText $setWslConfScript -AsRoot
                if ($upd.ExitCode -ne 0) {
                    Stop-Install "Failed to update /etc/wsl.conf in $distro (exit $($upd.ExitCode))."
                }
                foreach ($uLine in $upd.Lines) {
                    if ($uLine -match '^__EXL3__backup=(.+)$') {
                        Write-Info "Backed up existing /etc/wsl.conf to $($Matches[1])."
                    }
                }
                Write-Info "Updated /etc/wsl.conf in $distro with [boot] systemd=true."
                $wslRestartNeeded = $true
            } else {
                Write-Host ''
                Write-Host "Add this to /etc/wsl.conf inside ${distro}:" -ForegroundColor Green
                Write-Host "  [boot]`n  systemd=true" -ForegroundColor Gray
                Write-Host ''
                Write-Host 'Then restart WSL and re-run:' -ForegroundColor Green
                Write-Host '  wsl --shutdown' -ForegroundColor Cyan
                Write-Host "  $rerunCmd" -ForegroundColor Cyan
                Stop-Install -Code 0
            }
        } elseif (-not $systemdActive) {
            Write-Info "/etc/wsl.conf already sets systemd=true, but systemd is not active yet in $distro."
            $wslRestartNeeded = $true
        } else {
            Write-Info 'systemd: active'
        }

        if ($wslRestartNeeded) {
            Write-Host ''
            Write-Warn 'WSL needs a restart (wsl --shutdown) to apply .wslconfig and/or systemd=true.'
            $nowRunningRes = Get-WslLines -WslExe $wslExe -Arguments @('--list', '--running', '--quiet')
            $nowRunning = if ($nowRunningRes.ExitCode -eq 0) { @($nowRunningRes.Lines | Where-Object { $_ -cmatch '^[A-Za-z0-9._-]+$' }) } else { $runningBefore }
            $otherRunning = @($nowRunning | Where-Object { $_ -cne $distro })
            if ($otherRunning.Count -gt 0) {
                Write-Warn "Other currently running WSL distros that will also stop: $($otherRunning -join ', ')"
            } else {
                Write-Warn 'Running wsl --shutdown stops all active WSL sessions.'
            }
            if (Confirm-YesNo -Prompt "Run 'wsl --shutdown' now and continue?" -DefaultYes $false -NonInteractiveDefault $false) {
                Write-Info 'Running wsl --shutdown...'
                $global:LASTEXITCODE = 1
                & $wslExe --shutdown
                $shutdownRc = if ($null -ne $global:LASTEXITCODE) { [int]$global:LASTEXITCODE } else { 1 }
                if ($shutdownRc -ne 0) {
                    Stop-Install "wsl --shutdown failed with exit code $shutdownRc." -Code $shutdownRc
                }
                Start-Sleep -Seconds 2
            } else {
                Write-Host ''
                Write-Host 'When ready, restart WSL and re-run this exact command:' -ForegroundColor Green
                Write-Host '  wsl --shutdown' -ForegroundColor Cyan
                Write-Host "  $rerunCmd" -ForegroundColor Cyan
                Stop-Install -Code 0
            }
        }

        # --- Clone/update repo inside Ubuntu and run setup/setup_wsl2.sh ---
        Write-Step "Setting up RDNA4 Lab inside $distro (MODEL=$model)"
        Write-Info 'Ubuntu may prompt for your sudo password to install ROCm and librocdxg packages.'

        $setupScript = @'
set -euo pipefail
MODEL=$1
REPO_URL='https://github.com/parth-thakre/rdna4-lab.git'
REPO_DIR="$HOME/exl3-rdna4-recipes"

case "$REPO_DIR/" in
    /mnt/[a-z]/*)
        echo "install.ps1: HOME ($HOME) is on a Windows drive; clone under your Linux home instead." >&2
        exit 1
        ;;
esac

if ! command -v git >/dev/null 2>&1 || ! command -v curl >/dev/null 2>&1; then
    echo "==> Installing git and curl"
    sudo apt-get update
    if [ -d /run/systemd/system ]; then
        sudo systemd-run --scope --quiet -p MemoryMax=4G -p MemorySwapMax=4G -- \
            apt-get install -y -o APT::Keep-Downloaded-Packages=false git curl
    else
        sudo apt-get install -y -o APT::Keep-Downloaded-Packages=false git curl
    fi
fi

if [ -L "$REPO_DIR" ]; then
    echo "install.ps1: refusing to run sudo setup from symlink $REPO_DIR." >&2
    echo "Remove or inspect $REPO_DIR, then re-run install.ps1 (or run ./setup/setup_wsl2.sh manually after reviewing it)." >&2
    exit 1
elif [ -e "$REPO_DIR" ]; then
    if [ ! -d "$REPO_DIR/.git" ] || ! git -C "$REPO_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        echo "install.ps1: $REPO_DIR exists and is not a git checkout of RDNA4 Lab." >&2
        echo "Review, move, or remove $REPO_DIR, then re-run install.ps1 (or run ./setup/setup_wsl2.sh manually after reviewing it)." >&2
        exit 1
    fi
    echo "==> Verifying existing $REPO_DIR before running sudo setup"
    origin_url=$(git -C "$REPO_DIR" remote get-url origin 2>/dev/null || true)
    case "${origin_url%.git}" in
        'https://github.com/parth-thakre/rdna4-lab'|'git@github.com:parth-thakre/rdna4-lab')
            ;;
        'https://github.com/parth-thakre/exl3-rdna4-recipes'|'git@github.com:parth-thakre/exl3-rdna4-recipes')
            git -C "$REPO_DIR" remote set-url origin "${origin_url/exl3-rdna4-recipes/rdna4-lab}"
            ;;
        *)
            echo "install.ps1: refusing to run sudo setup from $REPO_DIR: origin remote is '${origin_url:-<none>}' (expected parth-thakre/rdna4-lab)." >&2
            echo "Inspect or move $REPO_DIR aside and re-run install.ps1, or review and run ./setup/setup_wsl2.sh manually." >&2
            exit 1
            ;;
    esac
    branch=$(git -C "$REPO_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || true)
    if [ "$branch" != "main" ]; then
        echo "install.ps1: refusing to run sudo setup from $REPO_DIR: current branch is '${branch:-<detached HEAD>}' (expected 'main')." >&2
        echo "Switch to main ('git -C \"$REPO_DIR\" checkout main') and re-run install.ps1, or review and run ./setup/setup_wsl2.sh manually." >&2
        exit 1
    fi
    if ! status_out=$(git -C "$REPO_DIR" status --porcelain); then
        echo "install.ps1: failed to check git status in $REPO_DIR." >&2
        exit 1
    fi
    if [ -n "$status_out" ]; then
        echo "install.ps1: refusing to run sudo setup from $REPO_DIR: working tree has local or untracked changes." >&2
        echo "Inspect with 'git -C \"$REPO_DIR\" status', stash/clean your changes and re-run install.ps1, or review and run ./setup/setup_wsl2.sh manually." >&2
        exit 1
    fi
    if ! git -C "$REPO_DIR" pull --ff-only origin main; then
        echo "install.ps1: refusing to run sudo setup from $REPO_DIR: 'git pull --ff-only origin main' failed." >&2
        echo "Check network access or resolve your local git history, then re-run install.ps1 or review and run ./setup/setup_wsl2.sh manually." >&2
        exit 1
    fi
    head_sha=$(git -C "$REPO_DIR" rev-parse HEAD)
    fetch_sha=$(git -C "$REPO_DIR" rev-parse FETCH_HEAD)
    if [ "$head_sha" != "$fetch_sha" ]; then
        echo "install.ps1: refusing to run sudo setup from $REPO_DIR: local main ($head_sha) differs from origin/main ($fetch_sha)." >&2
        echo "Align main with origin/main and re-run install.ps1, or review and run ./setup/setup_wsl2.sh manually." >&2
        exit 1
    fi
else
    echo "==> Cloning $REPO_URL into $REPO_DIR"
    git clone --branch main "$REPO_URL" "$REPO_DIR"
fi

[ -f "$REPO_DIR/setup/setup_wsl2.sh" ] || {
    echo "install.ps1: $REPO_DIR/setup/setup_wsl2.sh not found" >&2
    exit 1
}

cd "$REPO_DIR"
MODEL="$MODEL" ./setup/setup_wsl2.sh
'@
        $setupExitCode = 1
        Invoke-WslBashInteractive -WslExe $wslExe -DistroName $distro -ScriptText $setupScript -ScriptArgs @($model) -ExitCode ([ref]$setupExitCode)
        if ($setupExitCode -ne 0) {
            Write-Host ''
            Write-Warn 'Re-run the same command after fixing the issue above to resume from where setup stopped:'
            Write-Host "  $rerunCmd" -ForegroundColor Cyan
            Stop-Install "Setup inside $distro exited with code $setupExitCode." -Code $setupExitCode
        }

        # --- Launch TabbyAPI unless NO_START=1 ---
        $wslStartCmd = "wsl -d $distro --exec /bin/bash -lc 'cd ~/exl3-rdna4-recipes && MODEL=$model ./serve/run_wsl2.sh'"
        if ($noStart) {
            Write-Step 'Setup complete (NO_START=1)'
            Write-Host 'Start TabbyAPI from PowerShell:' -ForegroundColor Green
            Write-Host "  $wslStartCmd" -ForegroundColor Cyan
            Write-Host "Or inside ${distro}:" -ForegroundColor Green
            Write-Host "  cd ~/exl3-rdna4-recipes && MODEL=$model ./serve/run_wsl2.sh" -ForegroundColor Cyan
            Write-Host 'OpenAI-compatible API: http://127.0.0.1:8096/v1'
            Write-Host 'API key (created on first start): ~/exl3-rdna4-recipes/tabbyAPI/api_tokens.yml'
            Stop-Install -Code 0
        }

        Write-Step "Starting TabbyAPI inside $distro (MODEL=$model)"
        Write-Info 'OpenAI-compatible API: http://127.0.0.1:8096/v1'
        Write-Info 'API key (created on first start): ~/exl3-rdna4-recipes/tabbyAPI/api_tokens.yml'
        Write-Info 'Stop with Ctrl+C here, or run ./serve/stop_tabby.sh inside WSL.'
        Write-Host ''

        $serveScript = @'
set -euo pipefail
MODEL=$1
cd "$HOME/exl3-rdna4-recipes"
exec env MODEL="$MODEL" ./serve/run_wsl2.sh
'@
        $serveExitCode = 1
        Invoke-WslBashInteractive -WslExe $wslExe -DistroName $distro -ScriptText $serveScript -ScriptArgs @($model) -ExitCode ([ref]$serveExitCode)
        if ($serveExitCode -eq 130) {
            Write-Host ''
            Write-Info 'TabbyAPI stopped.'
            Stop-Install -Code 0
        }
        if ($serveExitCode -ne 0) {
            Write-Host ''
            Write-Warn "TabbyAPI exited with code $serveExitCode. Setup is complete; start again later with:"
            Write-Host "  $wslStartCmd" -ForegroundColor Cyan
            Write-Info 'API endpoint: http://127.0.0.1:8096/v1  |  API key: ~/exl3-rdna4-recipes/tabbyAPI/api_tokens.yml'
            Stop-Install -Code $serveExitCode
        }
    } catch [System.OperationCanceledException] {
        if ($_.Exception.Message -match '^__EXL3_STOP__:(-?\d+)$') {
            $exitCode = [int]$Matches[1]
        } else {
            throw
        }
    } finally {
        if ($hadWslUtf8) {
            $env:WSL_UTF8 = $prevWslUtf8
        } else {
            Remove-Item Env:WSL_UTF8 -ErrorAction SilentlyContinue
        }
    }

    if ($exitCode -ne 0) {
        if ($isScriptFile) {
            exit $exitCode
        }
        $global:LASTEXITCODE = $exitCode
    }
}
