; Inno Setup script. Build:  iscc /DAppVersion=3.2.0 packaging\installer.iss   (after PyInstaller)
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
[Setup]
AppId={{86278A41-178D-42DD-A913-346F37BEF966}
AppName=PPI Attendance
AppVersion={#AppVersion}
AppPublisher=RoboCAM / PPI
DefaultDirName={autopf}\PPI Attendance
DefaultGroupName=PPI Attendance
UninstallDisplayIcon={app}\PPI-Attendance.exe
SetupIconFile=icon.ico
OutputDir=..\dist-installer
OutputBaseFilename=PPI-Attendance-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
RestartApplications=no
WizardStyle=modern
DisableProgramGroupPage=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: checkedonce
Name: "startup"; Description: "Start automatically when Windows starts (recommended for the attendance bot)"; Flags: unchecked

[Files]
Source: "..\dist\PPI-Attendance\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion createallsubdirs

[Icons]
Name: "{group}\PPI Attendance"; Filename: "{app}\PPI-Attendance.exe"
Name: "{autodesktop}\PPI Attendance"; Filename: "{app}\PPI-Attendance.exe"; Tasks: desktopicon
Name: "{userstartup}\PPI Attendance"; Filename: "{app}\PPI-Attendance.exe"; Tasks: startup

[Run]
Filename: "{app}\PPI-Attendance.exe"; Description: "Open PPI Attendance now"; Flags: nowait postinstall skipifsilent
; User data lives in %LOCALAPPDATA%\PPI-Attendance and is intentionally NOT removed on uninstall/upgrade.
