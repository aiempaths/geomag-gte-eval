param()
# One-shot poster run for the scheduled/loop poster: runs publish_results.py and logs output.
# results_poster.log and results_poster.lock are covered by *.log/*.lock patterns — never published.
$dir = Split-Path -Parent $PSScriptRoot
$log = Join-Path $dir 'results_poster.log'
$lock = Join-Path $dir 'results_poster.lock'
$py = Join-Path $dir 'venv\Scripts\python.exe'
$script = Join-Path $dir 'scripts\publish_results.py'

# skip if another poster run is still active (lock younger than 30 min)
if (Test-Path $lock) {
    $age = (Get-Date) - (Get-Item $lock).LastWriteTime
    if ($age.TotalMinutes -lt 30) {
        Add-Content -Path $log -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') skipping: another poster run is active"
        exit 0
    }
}
New-Item -ItemType File -Path $lock -Force | Out-Null
try {
    Add-Content -Path $log -Value "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') poster run start ====="
    $out = & $py $script 2>&1 | Out-String
    Add-Content -Path $log -Value $out.TrimEnd()
    Add-Content -Path $log -Value "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') poster run end ====="
} finally {
    Remove-Item $lock -ErrorAction SilentlyContinue
}
