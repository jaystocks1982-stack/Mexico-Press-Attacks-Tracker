@echo off
setlocal
cd /d "%~dp0"
set "TARGET=C:\Tools\MexicoPressTracker"

echo Installing dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo ERROR: pip install failed.
  pause
  exit /b 1
)

echo.
echo Building MexicoPressTracker (onedir, then flattened into %TARGET%)...
python -m PyInstaller --clean --noconfirm --onedir --noconsole --name MexicoPressTracker --icon=app_icon.ico --collect-all customtkinter --collect-all matplotlib --collect-all PIL --collect-all reportlab --collect-all bs4 --add-data "mexico_states.geojson;." --add-data "app_icon.ico;." --add-data "mexico_flag_source.jpg;." --add-data "theme_burgundy.json;." app.py
if errorlevel 1 (
  echo ERROR: PyInstaller build failed.
  pause
  exit /b 1
)

REM flatten the bundle straight into %TARGET% (exe + _internal at top level)
xcopy /E /I /Y "dist\MexicoPressTracker\*" "%TARGET%\"
rmdir /s /q "build" 2>nul
rmdir /s /q "dist" 2>nul

echo.
echo Done: "%TARGET%\MexicoPressTracker.exe"
echo Your records live in: "%TARGET%\incidents.db"
pause
