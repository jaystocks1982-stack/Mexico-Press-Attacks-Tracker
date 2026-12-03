$iscc = "${env:LOCALAPPDATA}\Programs\Inno Setup 6\ISCC.exe"
Set-Location 'C:/Tools/MexicoPressTracker/src'
& $iscc 'C:/Tools/MexicoPressTracker/src/installer.iss' 2>&1 | Select-Object -Last 3
Write-Host "ISCC_EXIT=$LASTEXITCODE"
Get-ChildItem 'C:/Tools/MexicoPressTracker/installer_output' | Select-Object Name, Length, LastWriteTime
git add -A
git commit -m 'installer.iss: user-scoped icon constants ({autodesktop}/{autoprograms}) to fix IPersistFile::Save 0x80070005 under PrivilegesRequired=lowest; recompiled setup'
git log --oneline -1
Remove-Item tmp_iss2.ps1 -Force
git add -A
git commit -m 'Drop helper tmp_iss2.ps1' 2>$null
git status --short
git log --oneline -2
Write-Host 'ISS DONE'
