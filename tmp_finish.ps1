Set-Location 'C:/Tools/MexicoPressTracker'
$p = Start-Process -FilePath 'C:/Tools/MexicoPressTracker/MexicoPressTracker.exe' -PassThru
Start-Sleep -Seconds 12
$alive = (Get-Process -Id $p.Id -ErrorAction SilentlyContinue) -ne $null
Write-Host "FROZEN_GUI_RUNNING=$alive"
if ($alive) { Stop-Process -Id $p.Id -Force }
Set-Location 'C:/Tools/MexicoPressTracker/src'
rm -f build13.ps1 tmp_casefile_test.py
git add -A
git commit -m 'CTkFont: italic=True -> slant="italic" (dossier narrative labels); async translation uses its own sqlite connection; rebuild exe via build_exe.bat steps'
git log --oneline -1
rm -f tmp_casefile_test.py
git add -A
git commit -m 'Drop helper' 2>$null
git status --short
git log --oneline -2
Write-Host 'DONE'
