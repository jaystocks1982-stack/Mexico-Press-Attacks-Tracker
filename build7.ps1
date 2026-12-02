Set-Location 'C:/Tools/MexicoPressTracker/src'
Remove-Item tmp_*.py, tmp_*.ps1 -Force -ErrorAction SilentlyContinue
$PY = 'C:\mptvenv\Scripts\python.exe'
Write-Host '== selftest (source) =='
& $PY app.py --selftest 2>&1 | Select-Object -Last 3
Write-Host '== pyinstaller =='
& $PY -m PyInstaller --clean --noconfirm --onedir --noconsole --name MexicoPressTracker --icon=app_icon.ico --collect-all customtkinter --collect-all matplotlib --collect-all PIL --collect-all reportlab --collect-all bs4 --collect-all argostranslate --collect-all ctranslate2 --collect-all minisbd --collect-all onnxruntime --collect-all sentencepiece --collect-all sacremoses --collect-all filelock --add-data 'mexico_states.geojson;.' --add-data 'app_icon.ico;.' --add-data 'mexico_flag_source.jpg;.' --add-data 'theme_burgundy.json;.' app.py 2>&1 | Select-Object -Last 5
Write-Host "PYINSTALLER_EXIT=$LASTEXITCODE"
if ($LASTEXITCODE -ne 0) { exit 1 }
Write-Host '== flatten into C:/Tools/MexicoPressTracker =='
Copy-Item -Recurse -Force 'dist/MexicoPressTracker/*' 'C:/Tools/MexicoPressTracker/'
Remove-Item -Recurse -Force build, dist
Write-Host '== argos models present =='
Get-ChildItem 'C:/Tools/MexicoPressTracker/argos_models' | Select-Object -ExpandProperty Name
Get-ChildItem 'C:/Tools/MexicoPressTracker/argos_data/argos-translate/minisbd' | Select-Object -ExpandProperty Name
Write-Host '== frozen selftest =='
Remove-Item 'C:/Tools/MexicoPressTracker/selftest_result.txt' -Force -ErrorAction SilentlyContinue
& 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' --selftest
Get-Content 'C:/Tools/MexicoPressTracker/selftest_result.txt' | Select-Object -Last 8
Write-Host '== GUI smoke (10s) =='
$p = Start-Process -FilePath 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' -PassThru
Start-Sleep -Seconds 10
$alive = (Get-Process -Id $p.Id -ErrorAction SilentlyContinue) -ne $null
Write-Host "GUI_RUNNING=$alive"
if ($alive) { Stop-Process -Id $p.Id -Force }
Write-Host '== db intact =='
& $PY -c "import sqlite3; c=sqlite3.connect('C:/Tools/MexicoPressTracker/incidents.db'); print('records still:', c.execute('select count(*) from incidents').fetchone()[0]); print('cache cols:', [r[1] for r in c.execute('PRAGMA table_info(incidents)') if 'notes_' in r[1] or 'perp_' in r[1]]); print('cache table:', c.execute(\"select count(*) from sqlite_master where name='translation_cache'\").fetchone()[0])"
Write-Host '== commit =='
git add -A
git commit -m 'Offline EN/ES narrative translation (argostranslate, cache-first + async, edit keeps originals); full UI/structured-field i18n; x64 build for ctranslate2'
git log --oneline -1
Remove-Item build7.ps1 -Force
git add -A
git commit -m 'Drop helper build7.ps1'
git log --oneline -1
git status --short
Write-Host 'BUILD7 DONE'
