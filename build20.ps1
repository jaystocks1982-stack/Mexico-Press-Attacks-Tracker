Set-Location 'C:/Tools/MexicoPressTracker/src'
Remove-Item tmp_cf4.py -Force -ErrorAction SilentlyContinue
Get-Process MexicoPressTracker -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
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
Set-Location 'C:/Tools/MexicoPressTracker'
Remove-Item selftest_result.txt -Force -ErrorAction SilentlyContinue
C:\mptvenv\Scripts\python.exe -c "import subprocess; r = subprocess.run(['C:/Tools/MexicoPressTracker/MexicoPressTracker.exe', '--selftest'], capture_output=True, text=True, timeout=900); print('selftest exit:', r.returncode)"
Get-Content 'C:/Tools/MexicoPressTracker/selftest_result.txt' | Select-Object -Last 1
$p = Start-Process -FilePath 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' -PassThru
Start-Sleep -Seconds 10
$alive = (Get-Process -Id $p.Id -ErrorAction SilentlyContinue) -ne $null
Write-Host "GUI_RUNNING=$alive"
if ($alive) { Stop-Process -Id $p.Id -Force }
Get-Item 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' | Select-Object Length, LastWriteTime
Set-Location 'C:/Tools/MexicoPressTracker/src'
git add -A
git commit -m 'CaseFileWindow: compact 96x114 sidebar portrait, 160x190 hero portrait in SUBJECT SUMMARY, larger summary typography (14/13pt, pady=4) with font-aware textbox height fitting'
git log --oneline -1
Remove-Item build20.ps1 -Force
git add -A
git commit -m 'Drop helper build20.ps1'
git status --short
git log --oneline -2
Write-Host 'BUILD20 DONE'
