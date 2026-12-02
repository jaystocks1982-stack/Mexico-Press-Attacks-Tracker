Get-Process MexicoPressTracker -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "killing $($_.Id)"; Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2
Set-Location 'C:/Tools/MexicoPressTracker/src'
if (Test-Path 'dist/MexicoPressTracker') {
  Get-ChildItem 'C:\mptvenv\Lib\site-packages\*.libs\*.dll' -ErrorAction SilentlyContinue | ForEach-Object {
    $pkg = $_.Directory.Name -replace '\.libs$', ''
    $dest = "dist\MexicoPressTracker\_internal\$pkg"
    if (Test-Path $dest) { Copy-Item $_.FullName -Destination $dest -Force }
  }
  Copy-Item -Recurse -Force 'dist/MexicoPressTracker/*' 'C:/Tools/MexicoPressTracker/'
  Remove-Item -Recurse -Force build, dist
  Write-Host 'COPY OK'
} else { Write-Host 'dist missing - rebuild needed' }
Set-Location 'C:/Tools/MexicoPressTracker'
Remove-Item selftest_result.txt -Force -ErrorAction SilentlyContinue
C:\mptvenv\Scripts\python.exe -c "import subprocess; r = subprocess.run(['C:/Tools/MexicoPressTracker/MexicoPressTracker.exe', '--selftest'], capture_output=True, text=True, timeout=900); print('exit:', r.returncode); print(r.stdout[-120:])"
Write-Host '== GUI smoke =='
$p = Start-Process -FilePath 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' -PassThru
Start-Sleep -Seconds 10
$alive = (Get-Process -Id $p.Id -ErrorAction SilentlyContinue) -ne $null
Write-Host "GUI_RUNNING=$alive"
if ($alive) { Stop-Process -Id $p.Id -Force }
Get-Item 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' | Select-Object Length, LastWriteTime
Set-Location 'C:/Tools/MexicoPressTracker/src'
git add -A
git commit -m 'print_pdf: unique temp file + print-verb fallback chain; timeline labels wrap dynamically on render and resize'
git log --oneline -1
Remove-Item build15.ps1, tmp_fix.ps1 -Force -ErrorAction SilentlyContinue
git add -A
git commit -m 'Drop helper build15.ps1' 2>$null
git status --short
git log --oneline -2
Write-Host 'FIX DONE'
