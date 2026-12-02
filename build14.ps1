Set-Location 'C:/Tools/MexicoPressTracker/src'
$PY = 'C:\mptvenv\Scripts\python.exe'
& $PY -m PyInstaller --clean --noconfirm --onedir --noconsole --name MexicoPressTracker --icon=app_icon.ico --collect-all customtkinter --collect-all matplotlib --collect-all PIL --collect-all reportlab --collect-all bs4 --collect-all argostranslate --collect-all ctranslate2 --collect-all minisbd --collect-all onnxruntime --collect-all sentencepiece --collect-all sacremoses --collect-all filelock --collect-all packaging --collect-all click --collect-all joblib --collect-all tqdm --collect-all regex --add-data 'mexico_states.geojson;.' --add-data 'app_icon.ico;.' --add-data 'mexico_flag_source.jpg;.' --add-data 'theme_burgundy.json;.' app.py 2>&1 | Select-Object -Last 2
Write-Host "PYINSTALLER_EXIT=$LASTEXITCODE"
if ($LASTEXITCODE -ne 0) { exit 1 }
Get-ChildItem 'C:\mptvenv\Lib\site-packages\*.libs\*.dll' -ErrorAction SilentlyContinue | ForEach-Object {
    $pkg = $_.Directory.Name -replace '\.libs$', ''
    $dest = "dist\MexicoPressTracker\_internal\$pkg"
    if (Test-Path $dest) { Copy-Item $_.FullName -Destination $dest -Force }
}
Copy-Item -Recurse -Force 'dist/MexicoPressTracker/*' 'C:/Tools/MexicoPressTracker/'
Remove-Item -Recurse -Force build, dist
Write-Host '== frozen selftest =='
Set-Location 'C:/Tools/MexicoPressTracker'
Remove-Item selftest_result.txt -Force -ErrorAction SilentlyContinue
C:\mptvenv\Scripts\python.exe -c "import subprocess; r = subprocess.run(['C:/Tools/MexicoPressTracker/MexicoPressTracker.exe', '--selftest'], capture_output=True, text=True, timeout=900); print('exit:', r.returncode); print(r.stdout[-200:])"
Get-Content 'C:/Tools/MexicoPressTracker/selftest_result.txt' | Select-Object -Last 3
Write-Host '== GUI smoke =='
$p = Start-Process -FilePath 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' -PassThru
Start-Sleep -Seconds 10
$alive = (Get-Process -Id $p.Id -ErrorAction SilentlyContinue) -ne $null
Write-Host "GUI_RUNNING=$alive"
if ($alive) { Stop-Process -Id $p.Id -Force }
Write-Host '== db =='
C:\mptvenv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('C:/Tools/MexicoPressTracker/incidents.db'); print('records:', c.execute('select count(*) from incidents').fetchone()[0]); print('journal:', c.execute('PRAGMA journal_mode').fetchone()[0])"
Set-Location 'C:/Tools/MexicoPressTracker/src'
git add -A
git commit -m 'Security/stability hardening: URL scheme + SSRF guard (_is_safe_web_url), XML-escape all PDF fields, unique temp print files, SQLite WAL+busy_timeout+foreign_keys, JSON import validation; selftest coverage'
git log --oneline -1
Remove-Item build14.ps1 -Force
git add -A
git commit -m 'Drop helper build14.ps1'
git status --short
git log --oneline -2
Write-Host 'BUILD14 DONE'
