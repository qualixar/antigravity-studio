# Antigravity Studio installer for Windows (PowerShell 5.1 and 7). No prerequisites.
#
#   irm https://raw.githubusercontent.com/qualixar/antigravity-studio/main/install.ps1 | iex
#   powershell -ExecutionPolicy Bypass -File install.ps1 --yes   # extra arguments go to `agstudio setup`
#
# What it does, all inside your own user profile (never as an administrator):
#   1. installs `uv` (Astral's Python tool manager) if it is not already there, at a pinned version
#   2. installs antigravity-studio with uv; uv downloads Python 3.12 itself if you do not have it
#   3. runs `agstudio setup` (or `agstudio doctor` if this build has no setup command yet)
# Re-running is safe: it reinstalls or upgrades in place. No telemetry, no other downloads.

param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$SetupArgs
)

# Pinned versions. Override from the environment, e.g. $env:AGSTUDIO_VERSION = "0.3.1"
$AgstudioVersion = if ($env:AGSTUDIO_VERSION) { $env:AGSTUDIO_VERSION } else { "0.3.1" }
$UvVersion = if ($env:UV_VERSION) { $env:UV_VERSION } else { "0.13.12" }
# Right after a release PyPI can take a minute to show the new version everywhere: retry a few times.
$InstallTries = if ($env:AGSTUDIO_INSTALL_TRIES) { $env:AGSTUDIO_INSTALL_TRIES } else { "5" }
$InstallWait = if ($env:AGSTUDIO_INSTALL_WAIT) { $env:AGSTUDIO_INSTALL_WAIT } else { "20" }

$ErrorActionPreference = "Stop"
$failed = $false

# Report one failure with one next step, then unwind to the end of the script. We never call `exit`
# here: when this runs through `irm | iex`, `exit` would close the user's PowerShell window.
$StopMarker = "AGSTUDIO_INSTALL_STOPPED"
function Stop-Install([string]$What, [string]$Next) {
    Write-Host ""
    Write-Host "Sorry, the install stopped: $What" -ForegroundColor Red
    Write-Host "Next step: $Next"
    throw $StopMarker
}

# Run a native command and return only its exit code. Native stderr output is progress text, not an error.
function Invoke-Native([string]$Exe, [string[]]$CmdArgs, [switch]$Quiet) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if ($Quiet) { & $Exe @CmdArgs *> $null } else { & $Exe @CmdArgs | Out-Host }
        return [int]$LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
}

function Find-Uv {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($candidate in @(
            (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
            (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe"))) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

try {
    # Reject odd version strings before they reach a URL or a command line.
    if ($AgstudioVersion -notmatch '^[0-9A-Za-z.+!-]+$' -or $UvVersion -notmatch '^[0-9A-Za-z.+!-]+$') {
        Stop-Install "AGSTUDIO_VERSION or UV_VERSION has unexpected characters." "remove them, or set plain versions such as 0.3.1."
    }
    # Windows PowerShell 5.1 may not offer TLS 1.2 by default; downloads need it.
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

    # Make the usual user-level install folders visible for the rest of this script.
    $env:Path = (Join-Path $env:USERPROFILE ".local\bin") + ";" + (Join-Path $env:USERPROFILE ".cargo\bin") + ";" + $env:Path

    Write-Host "Antigravity Studio installer (version $AgstudioVersion)"
    Write-Host "This sets everything up in your user folder. It does not need administrator rights."
    Write-Host ""

    # ---- Step 1 of 3: uv ----------------------------------------------------------
    Write-Host "Step 1 of 3: getting the installer (uv)..."
    $uv = Find-Uv
    if ($uv) {
        Write-Host "  uv is already installed, skipping."
    }
    else {
        Write-Host "  Installing uv $UvVersion from astral.sh (a small download)..."
        try {
            Invoke-RestMethod "https://astral.sh/uv/$UvVersion/install.ps1" | Invoke-Expression
        }
        catch {
            Stop-Install "could not download or run the uv installer ($($_.Exception.Message))." "check your internet connection and run this installer again."
        }
        $env:Path = (Join-Path $env:USERPROFILE ".local\bin") + ";" + $env:Path
        $uv = Find-Uv
        if (-not $uv) {
            Stop-Install "uv was installed but could not be found afterwards." "open a new PowerShell window and run this installer again."
        }
    }

    # ---- Step 2 of 3: antigravity-studio ------------------------------------------
    Write-Host ""
    Write-Host "Step 2 of 3: installing Antigravity Studio $AgstudioVersion..."
    Write-Host "  (If you have no Python 3.12, uv downloads one just for this tool. Nothing else changes.)"
    if (($InstallTries -notmatch '^[0-9]+$') -or ($InstallWait -notmatch '^[0-9]+$')) {
        Stop-Install "AGSTUDIO_INSTALL_TRIES or AGSTUDIO_INSTALL_WAIT is not a whole number." "remove them, or set plain numbers such as 5 and 20."
    }
    $tries = [int]$InstallTries
    $code = 1
    for ($try = 1; $try -le $tries; $try++) {
        # After the first try, --refresh makes uv ask PyPI again instead of trusting its cached index.
        $installArgs = @("tool", "install", "--python", "3.12", "--force")
        if ($try -gt 1) { $installArgs += "--refresh" }
        $code = Invoke-Native $uv ($installArgs + @("antigravity-studio==$AgstudioVersion"))
        if ($code -eq 0) { break }
        if ($try -lt $tries) {
            Write-Host "  PyPI may still be publishing version $AgstudioVersion (this can take a minute after a release)."
            Write-Host "  Trying again in $InstallWait seconds (attempt $($try + 1) of $tries)..."
            Start-Sleep -Seconds ([int]$InstallWait)
        }
    }
    if ($code -ne 0) {
        Stop-Install "uv could not install antigravity-studio $AgstudioVersion after $tries tries." "check your internet connection, wait a few minutes, then run this installer again."
    }

    # Make sure the tool folder is on PATH for new terminals too (safe to repeat).
    [void](Invoke-Native $uv @("tool", "update-shell") -Quiet)
    $env:Path = (Join-Path $env:USERPROFILE ".local\bin") + ";" + $env:Path
    if (-not (Get-Command agstudio -ErrorAction SilentlyContinue)) {
        Stop-Install "the agstudio command was installed but is not on your PATH yet." "open a new PowerShell window and type: agstudio doctor"
    }

    # ---- Step 3 of 3: setup -------------------------------------------------------
    Write-Host ""
    Write-Host "Step 3 of 3: setting up Antigravity Studio..."
    $helpCode = Invoke-Native "agstudio" @("setup", "--help") -Quiet
    if ($helpCode -eq 0) {
        $setupCmd = @("setup")
        if ($SetupArgs) { $setupCmd += $SetupArgs }
        $code = Invoke-Native "agstudio" $setupCmd
        if ($code -ne 0) {
            Stop-Install "agstudio setup did not finish." "run: agstudio doctor   (it lists what is missing and how to fix it)."
        }
    }
    else {
        [void](Invoke-Native "agstudio" @("doctor"))
        Write-Host ""
        Write-Host "Next steps:"
        Write-Host "  1. Install the Antigravity plugin:  agstudio install-plugin --target antigravity"
        Write-Host "  2. Restart Antigravity, then ask it to make a short film."
    }

    Write-Host ""
    Write-Host "All done. If a new window says 'agstudio' is not recognized, close it and open another."
}
catch {
    if ($_.Exception.Message -ne $StopMarker) {
        Write-Host ""
        Write-Host "Sorry, the install stopped unexpectedly: $($_.Exception.Message)" -ForegroundColor Red
        Write-Host "Next step: run the installer again. If it keeps failing, open an issue at https://github.com/qualixar/antigravity-studio/issues"
    }
    $failed = $true
}

# Report failure to the caller without closing an interactive window (exit only when run as a file).
if ($failed) {
    $global:LASTEXITCODE = 1
    if ($PSCommandPath) { exit 1 }
}
