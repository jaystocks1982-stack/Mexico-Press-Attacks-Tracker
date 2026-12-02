Set-Location 'C:/Tools/MexicoPressTracker/src'
Remove-Item tmp_*.py, tmp_*.ps1 -Force -ErrorAction SilentlyContinue
$PY = 'C:\mptvenv\Scripts\python.exe'
Write-Host '== source selftest =='
& $PY app.py --selftest 2>&1 | Select-Object -Last 2
Write-Host '== pyinstaller =='
& $PY -m PyInstaller --clean --noconfirm --onedir --noconsole --name MexicoPressTracker --icon=app_icon.ico --collect-all customtkinter --collect-all matplotlib --collect-all PIL --collect-all reportlab --collect-all bs4 --collect-all argostranslate --collect-all ctranslate2 --collect-all minisbd --collect-all onnxruntime --collect-all sentencepiece --collect-all sacremoses --collect-all filelock --collect-all packaging --collect-all click --collect-all joblib --collect-all tqdm --collect-all regex --add-data 'mexico_states.geojson;.' --add-data 'app_icon.ico;.' --add-data 'mexico_flag_source.jpg;.' --add-data 'theme_burgundy.json;.' app.py 2>&1 | Select-Object -Last 3
Write-Host "PYINSTALLER_EXIT=$LASTEXITCODE"
if ($LASTEXITCODE -ne 0) { exit 1 }
Copy-Item -Recurse -Force 'dist/MexicoPressTracker/*' 'C:/Tools/MexicoPressTracker/'
Remove-Item -Recurse -Force build, dist
Write-Host '== frozen selftest =='
Set-Location 'C:/Tools/MexicoPressTracker'
Remove-Item selftest_result.txt -Force -ErrorAction SilentlyContinue
C:\mptvenv\Scripts\python.exe -c "import subprocess; r = subprocess.run(['C:/Tools/MexicoPressTracker/MexicoPressTracker.exe', '--selftest'], capture_output=True, text=True, timeout=900); print('exit:', r.returncode); print(r.stdout[-400:])"
if (Test-Path 'C:/Tools/MexicoPressTracker/selftest_result.txt') { Get-Content 'C:/Tools/MexicoPressTracker/selftest_result.txt' | Select-Object -Last 6 }
Write-Host '== GUI smoke (10s) =='
$p = Start-Process -FilePath 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' -PassThru
Start-Sleep -Seconds 10
$alive = (Get-Process -Id $p.Id -ErrorAction SilentlyContinue) -ne $null
Write-Host "GUI_RUNNING=$alive"
if ($alive) { Stop-Process -Id $p.Id -Force }
Write-Host '== db check =='
C:\mptvenv\Scripts\python.exe C:\Tools\MexicoPressTracker\src\tmp_dbcheck.py
Set-Location 'C:/Tools/MexicoPressTracker/src'
Write-Host '== commit =='
git add -A
git commit -m 'Bundle argostranslate runtime deps (packaging/click/joblib/tqdm/regex) + stanza stub injected at runtime; rebuild exe'
git log --oneline -1
Remove-Item build8.ps1 -Force
git add -A
git commit -m 'Drop helper build8.ps1'
git log --oneline -1
git status --short
Write-Host 'BUILD8 DONE'
