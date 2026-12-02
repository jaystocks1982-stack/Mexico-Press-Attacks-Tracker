Set-Location 'C:/Tools/MexicoPressTracker/src'
$PY = 'C:\mptvenv\Scripts\python.exe'
& $PY -m PyInstaller --clean --noconfirm --onedir --noconsole --name MexicoPressTracker --icon=app_icon.ico --collect-all customtkinter --collect-all matplotlib --collect-all PIL --collect-all reportlab --collect-all bs4 --collect-all argostranslate --collect-all ctranslate2 --collect-all minisbd --collect-all onnxruntime --collect-all sentencepiece --collect-all sacremoses --collect-all filelock --collect-all packaging --collect-all click --collect-all joblib --collect-all tqdm --collect-all regex --add-data 'mexico_states.geojson;.' --add-data 'app_icon.ico;.' --add-data 'mexico_flag_source.jpg;.' --add-data 'theme_burgundy.json;.' app.py 2>&1 | Select-Object -Last 2
Write-Host "PYINSTALLER_EXIT=$LASTEXITCODE"
Copy-Item -Recurse -Force 'dist/MexicoPressTracker/*' 'C:/Tools/MexicoPressTracker/'
Remove-Item -Recurse -Force build, dist
Set-Location 'C:/Tools/MexicoPressTracker'
Remove-Item selftest_result.txt, argos_debug.txt -Force -ErrorAction SilentlyContinue
C:\mptvenv\Scripts\python.exe -c "import subprocess; r = subprocess.run(['C:/Tools/MexicoPressTracker/MexicoPressTracker.exe', '--selftest'], capture_output=True, text=True, timeout=900); print('exit:', r.returncode); print(r.stdout[-300:])"
if (Test-Path 'C:/Tools/MexicoPressTracker/selftest_result.txt') { Get-Content 'C:/Tools/MexicoPressTracker/selftest_result.txt' | Select-Object -Last 5 }
if (Test-Path 'C:/Tools/MexicoPressTracker/argos_debug.txt') { Write-Host '== ARGOS DEBUG =='; Get-Content 'C:/Tools/MexicoPressTracker/argos_debug.txt' }
Write-Host 'BUILD9 DONE'
