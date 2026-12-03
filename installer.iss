; Mexico Press Attacks Tracker - Inno Setup script
; Build: ISCC.exe installer.iss
; Installs per-user into %LOCALAPPDATA%\Programs\MexicoPressTracker so the app
; can write incidents.db / ui_settings.json next to the .exe (standard users
; cannot write inside C:\Program Files).

[Setup]
AppName=Mexico Press Attacks Tracker
AppVersion=1.0.0
AppPublisher=Jan-Albert Hootsen
DefaultDirName={autopf}\MexicoPressTracker
DefaultGroupName=Mexico Press Attacks Tracker
SetupIconFile=C:\Tools\MexicoPressTracker\src\app_icon.ico
UninstallDisplayIcon={app}\MexicoPressTracker.exe
OutputDir=C:\Tools\MexicoPressTracker\installer_output
OutputBaseFilename=MexicoPressTracker_Setup_v1.0.0
Compression=lzma2/normal
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

[Files]
Source: "C:\Tools\MexicoPressTracker\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "incidents.db*,photos\*,backups\*,ui_settings.json,flag_header_cache_*.png,src\*,installer_output\*,*.log,*.txt,*.db-wal,*.db-shm"

[Icons]
; user-scoped constants: under PrivilegesRequired=lowest the common (all-users)
; Desktop/Start Menu are not writable, which caused IPersistFile::Save 0x80070005.
Name: "{autoprograms}\Mexico Press Attacks Tracker\Mexico Press Attacks Tracker"; Filename: "{app}\MexicoPressTracker.exe"; IconFilename: "{app}\MexicoPressTracker.exe"
Name: "{autoprograms}\Mexico Press Attacks Tracker\Uninstall Mexico Press Attacks Tracker"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Mexico Press Attacks Tracker"; Filename: "{app}\MexicoPressTracker.exe"; IconFilename: "{app}\MexicoPressTracker.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Run]
Filename: "{app}\MexicoPressTracker.exe"; Description: "{cm:LaunchProgram,Mexico Press Attacks Tracker}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\flag_header_cache_*.png"
Type: files; Name: "{app}\ui_settings.json"
