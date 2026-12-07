param(
    [int]$IntervalMinutes = 60
)
# Long-running background poster: runs scripts/post_results_task.ps1 every
# $IntervalMinutes. Started via Start-Process (same pattern as run_daemon.ps1)
# and via the Startup folder launcher, so it survives logon.
# Logs to results_poster.log (*.log is gitignored — never published).
$dir = Split-Path -Parent $PSScriptRoot
$log = Join-Path $dir 'results_poster.log'
Add-Content -Path $log -Value "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') poster LOOP started (interval ${IntervalMinutes}m, pid $PID) ====="
while ($true) {
    try {
        & (Join-Path $dir 'scripts\post_results_task.ps1')
    } catch {
        Add-Content -Path $log -Value "poster loop error: $_"
    }
    Start-Sleep -Seconds ($IntervalMinutes * 60)
}
