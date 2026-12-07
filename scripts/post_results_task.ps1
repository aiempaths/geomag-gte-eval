param()
# One-shot poster run for the scheduled task: runs publish_results.py and logs output.
# results_poster.log is covered by *.log in .gitignore — never published.
$dir = Split-Path -Parent $PSScriptRoot
$log = Join-Path $dir 'results_poster.log'
$py = Join-Path $dir 'venv\Scripts\python.exe'
$script = Join-Path $dir 'scripts\publish_results.py'

Add-Content -Path $log -Value "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') poster run start ====="
$out = & $py $script 2>&1 | Out-String
Add-Content -Path $log -Value $out.TrimEnd()
Add-Content -Path $log -Value "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') poster run end ====="
