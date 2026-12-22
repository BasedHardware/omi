# Run only on the disposable Windows build runner. Exercise the shipped main,
# preload and renderer together, without clicking an identity provider.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows') {
    throw 'Use the Windows Actions runner for the packaged login check.'
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes

function Test-LoginWindow([int]$ProcessId) {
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

$exe = (Resolve-Path "$PSScriptRoot/../dist/win-unpacked/omi-windows.exe").Path
$profileDir = Join-Path $env:RUNNER_TEMP ("omi-login-" + [guid]::NewGuid())
$start = [System.Diagnostics.ProcessStartInfo]::new($exe)
$start.UseShellExecute = $false
$start.EnvironmentVariables.Remove('ELECTRON_RUN_AS_NODE')
$start.Arguments = "--user-data-dir=`"$profileDir`" --force-renderer-accessibility"
$app = [System.Diagnostics.Process]::Start($start)
try {
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    $visibleSince = $null
    while ($clock.Elapsed.TotalSeconds -lt 60) {
        if ($app.HasExited) { throw "Omi exited before login (code $($app.ExitCode))." }
        if (Test-LoginWindow $app.Id) {
            if ($null -eq $visibleSince) { $visibleSince = $clock.Elapsed }
            if (($clock.Elapsed - $visibleSince).TotalSeconds -ge 2 -and !$app.HasExited) {
                Write-Host 'Packaged Omi displayed both enabled sign-in buttons for two seconds.'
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
