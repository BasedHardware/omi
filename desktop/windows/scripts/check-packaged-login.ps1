# Run only on the disposable Windows build runner. Exercise the shipped main,
# preload and renderer together, without clicking an identity provider.
param([switch]$Installed, [switch]$Upgrade, [switch]$StableCandidate)

$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows') {
    throw 'Use the Windows Actions runner for the packaged login check.'
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes

function Test-LoginWindow([int]$ProcessId, [bool]$Legacy) {
    $owned = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $ProcessId)
    $windows = [System.Windows.Automation.AutomationElement]::RootElement.FindAll(
        [System.Windows.Automation.TreeScope]::Children, $owned)
    $buttons = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Button)
    foreach ($window in $windows) {
        try {
            if ($window.Current.IsOffscreen) { continue }
            $names = foreach ($button in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $buttons)) {
                $state = $button.Current
                if ($state.IsEnabled -and !$state.IsOffscreen) { $state.Name }
            }
            if ($Legacy) {
                if ($names -contains 'Sign in with Google') { return $true }
                continue
            }
            if ($names -contains 'Continue with Apple' -and $names -contains 'Continue with Google') {
                return $true
            }
        } catch [System.Windows.Automation.ElementNotAvailableException] {
            # A window or its controls can be replaced during startup.
            continue
        }
    }
    return $false
}

function Assert-Login([string]$appDir, [string]$profileDir, [bool]$Legacy) {
    $exe = (Resolve-Path "$appDir/omi-windows.exe").Path
    $start = [System.Diagnostics.ProcessStartInfo]::new($exe)
    $start.UseShellExecute = $false
    $start.WorkingDirectory = $appDir
    $start.EnvironmentVariables.Remove('ELECTRON_RUN_AS_NODE')
    $start.Arguments = "--user-data-dir=`"$profileDir`" --force-renderer-accessibility"
    $app = [System.Diagnostics.Process]::Start($start)
    try {
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        $visibleSince = $null
        while ($clock.Elapsed.TotalSeconds -lt 60) {
            if ($app.HasExited) { throw "Omi exited before login (code $($app.ExitCode))." }
            if (Test-LoginWindow $app.Id $Legacy) {
                if ($null -eq $visibleSince) { $visibleSince = $clock.Elapsed }
                if (($clock.Elapsed - $visibleSince).TotalSeconds -ge 2 -and !$app.HasExited) {
                    if ($Legacy) { Write-Host 'Legacy login displayed Google sign-in for two seconds.' }
                    else { Write-Host 'Packaged Omi displayed both enabled sign-in buttons for two seconds.' }
                    return
                }
            } else {
                $visibleSince = $null
            }
            Start-Sleep -Milliseconds 500
        }
        throw 'Packaged Omi did not reach the sign-in screen within 60 seconds.'
    } finally {
        # Close-to-tray would leave the app and its helpers running during artifact upload.
        if (!$app.HasExited) {
            taskkill.exe /PID $app.Id /T /F
            if (!$app.WaitForExit(5000)) { throw 'Could not stop the packaged app.' }
        }
        $app.Dispose()
    }
}

function Install-Omi([string]$Setup, [string]$Destination) {
    # The upgrade must discover the existing per-user path without /D.
    $arguments = '/S /currentuser'
    if ($Destination) { $arguments += " /D=$Destination" }
    $installer = Start-Process -FilePath $Setup -ArgumentList $arguments -Wait -PassThru
    if ($installer.ExitCode -ne 0) { throw "NSIS failed (code $($installer.ExitCode))." }
}

# The separate 1.0.1 workflow checks out this script alongside the frozen client.
$root = if ($StableCandidate) { (Get-Location).Path } else { "$PSScriptRoot/.." }
$dist = (Resolve-Path "$root/dist").Path
$appDir = Join-Path $dist 'win-unpacked'
$profileDir = Join-Path $env:RUNNER_TEMP ("omi-login-" + [guid]::NewGuid())
if ($Installed -or $Upgrade -or $StableCandidate) {
    if ($env:OMI_RUNNER_ENVIRONMENT -ne 'github-hosted') {
        throw 'Only install on a disposable GitHub-hosted Windows runner.'
    }
    $version = (Get-Content -Raw "$root/package.json" | ConvertFrom-Json).version
    $setup = (Resolve-Path "$dist/Omi-for-Windows-Setup-$version.exe").Path
    $target = Join-Path $env:RUNNER_TEMP ("Omi install " + [guid]::NewGuid())
    if (Test-Path -LiteralPath $target) { throw 'Expected a fresh install path.' }
    if ($StableCandidate) {
        if ($Upgrade -or $Installed -or $version -ne '1.0.1' -or $env:OMI_DB_PATH -or (Test-Path $profileDir)) {
            throw 'Expected the isolated Windows 1.0.1 candidate and a fresh profile.'
        }
        # UUID.v5 of com.omiwindows.app in electron-builder's NSIS namespace.
        $guid = '7f6dd0c9-104b-50d4-9bd9-8baad05b4a2e'
        $installKey = "Software\$guid"
        $uninstallKey = "Software\Microsoft\Windows\CurrentVersion\Uninstall\$guid"
        foreach ($hive in 'HKCU:', 'HKLM:') {
            foreach ($view in 'Software', 'Software\WOW6432Node') {
                if ((Test-Path "$hive\$view\$guid") -or
                    (Test-Path "$hive\$view\Microsoft\Windows\CurrentVersion\Uninstall\$guid")) {
                    throw 'Unexpected existing Windows installation on the disposable runner.'
                }
            }
        }
    }
    if ($Upgrade) {
        if ($env:OMI_DB_PATH -or (Test-Path -LiteralPath $profileDir)) { throw 'Expected a disposable profile.' }
        # The public alias under this tag contains the working 1.0.0 fallback.
        # The versioned installer in that release cannot start (#10738).
        $old = Join-Path $env:RUNNER_TEMP ("stable-" + [guid]::NewGuid() + ".exe")
        $url = 'https://github.com/BasedHardware/omi/releases/download/v1.0.1-windows/omi-setup.exe'
        curl.exe --fail --silent --show-error --location --proto '=https' --retry 2 --retry-max-time 180 --max-time 120 --output $old $url
        if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $old).Hash -ne '22d93727f5150e89a41425b9a77549c9b9d6125ac1c13ac585a8b7d635c72658') {
            throw 'Could not verify the public Windows 1.0.0 installer.'
        }
        Install-Omi $old $target
        if ((Get-FileHash -LiteralPath "$target/resources/app.asar").Hash -ne '782efbe9b705cc1ad16c319fd3b59ff66828fc17597dd0966869c0af30abf438') {
            throw 'The installed baseline is not the inspected 1.0.0 package.'
        }
        Assert-Login $target $profileDir $true
        python -I "$PSScriptRoot/check-upgrade-profile.py" seed $profileDir
        if ($LASTEXITCODE -ne 0) { throw 'Could not seed the legacy profile.' }
        Install-Omi $setup ''
    } else {
        # NSIS consumes the entire unquoted remainder of the command line after /D=.
        Install-Omi $setup $target
    }
    foreach ($file in 'omi-windows.exe', 'resources/app.asar') {
        $expected = Get-FileHash -LiteralPath (Join-Path $appDir $file)
        $actual = Get-FileHash -LiteralPath (Join-Path $target $file)
        if ($actual.Hash -ne $expected.Hash) { throw "Installed $file differs from the build." }
    }
    $appDir = $target
}
if ($StableCandidate) {
    if ((Test-Path "HKLM:\$installKey") -or (Test-Path "HKLM:\$uninstallKey") -or
        (Get-ItemPropertyValue "HKCU:\$installKey" InstallLocation) -ne $appDir -or
        (Get-ItemPropertyValue "HKCU:\$uninstallKey" DisplayVersion) -ne '1.0.1') {
        throw 'Expected a per-user installation at the disposable path.'
    }
    # Exercise Sentry -> debug -> ms from the installed archive before launching the UI.
    node --input-type=module -e "import { verifyPackagedMainRuntime } from '../../validation/desktop/windows/scripts/verify-packaged-main-runtime.mjs'; console.log(verifyPackagedMainRuntime({ unpackedDir: process.argv[1] }).msPath)" $appDir
    if ($LASTEXITCODE) { throw 'The installed application is missing a runtime dependency.' }
}
Assert-Login $appDir $profileDir $StableCandidate.IsPresent
if ($Upgrade) {
    python -I "$PSScriptRoot/check-upgrade-profile.py" verify $profileDir
    if ($LASTEXITCODE -ne 0) { throw 'The upgraded profile did not preserve the local recording.' }
}
