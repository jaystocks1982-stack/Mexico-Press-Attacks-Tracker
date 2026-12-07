@echo off
setlocal
cd /d "%~dp0"
set "TARGET=C:\Tools\MexicoPressTracker"
rem Build interpreter: x64 Python 3.13 venv (ctranslate2 has no ARM64 wheels;
rem the x64 exe runs fine on Windows 11 ARM64 via emulation).
set "PY=C:\mptvenv\Scripts\python.exe"

echo Building MexicoPressTracker (onedir, then flattened into %TARGET%)...
"%PY%" -m PyInstaller --clean --noconfirm --onedir --noconsole --name MexicoPressTracker --icon=app_icon.ico --manifest "dpi_aware.manifest" --splash "assets\splash.png" --collect-all circlify --collect-all customtkinter --collect-all matplotlib --collect-all PIL --collect-all reportlab --collect-all bs4 --collect-all argostranslate --collect-all ctranslate2 --collect-all minisbd --collect-all onnxruntime --collect-all sentencepiece --collect-all sacremoses --collect-all filelock --collect-all packaging --collect-all click --collect-all joblib --collect-all tqdm --collect-all regex --add-data "mexico_states.geojson;." --add-data "app_icon.ico;." --add-data "mexico_flag_source.jpg;." --add-data "theme_burgundy.json;." app.py
if errorlevel 1 (
  echo ERROR: PyInstaller build failed.
  pause
  exit /b 1
)

REM flatten the bundle straight into %TARGET% (exe + _internal at top level)
REM first: copy auditwheel *.libs dependency DLLs next to their packages in _internal
for /d %%D in ("C:\mptvenv\Lib\site-packages\*.libs") do (
  for %%F in ("%%D\*.dll") do (
    if exist "dist\MexicoPressTracker\_internal\%%~nD" copy /Y "%%F" "dist\MexicoPressTracker\_internal\%%~nD\" >nul
  )
)
xcopy /E /I /Y "dist\MexicoPressTracker\*" "%TARGET%\"
rmdir /s /q "build" 2>nul
rmdir /s /q "dist" 2>nul
rmdir /s /q "build" 2>nul
rmdir /s /q "dist" 2>nul

echo.
echo Done: "%TARGET%\MexicoPressTracker.exe"
echo Your records live in: "%TARGET%\incidents.db"
echo Offline translation models: "%TARGET%\argos_models" + "%TARGET%\argos_data"
pause
