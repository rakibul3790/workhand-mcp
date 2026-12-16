; Inno Setup script -> dist\Workhand-Setup-<version>.exe
; Installs per-user (no admin needed) into %LOCALAPPDATA%\Programs\Workhand.
#define AppVer GetEnv("WH_VERSION")
#if AppVer == ""
  #define AppVer "0.0.0"
#endif

[Setup]
AppId={{6F1E9B2C-4A7D-4E31-9C55-2B7D0A8E5F41}
AppName=Workhand
AppVersion={#AppVer}
AppVerName=Workhand {#AppVer}
AppPublisher=MD Rakibul Islam
AppPublisherURL=https://github.com/rakibul3790/workhand-mcp
AppSupportURL=https://github.com/rakibul3790/workhand-mcp/issues
DefaultDirName={localappdata}\Programs\Workhand
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Workhand-Setup-{#AppVer}
SetupIconFile=workhand.ico
UninstallDisplayIcon={app}\Workhand.exe
UninstallDisplayName=Workhand
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "autostart"; Description: "Start Workhand automatically when Windows starts (recommended)"; GroupDescription: "Startup:"
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\Workhand\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Workhand"; Filename: "{app}\Workhand.exe"; Comment: "Let your AI use this PC, safely"
Name: "{autodesktop}\Workhand"; Filename: "{app}\Workhand.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Workhand"; \
  ValueData: """{app}\Workhand.exe"" app --no-open"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Workhand.exe"; Description: "Open Workhand now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/c taskkill /f /im Workhand.exe"; Flags: runhidden; RunOnceId: "StopWorkhand"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  R: Integer;
begin
  { stop a running copy so its files can be updated }
  Exec(ExpandConstant('{cmd}'), '/c taskkill /f /im Workhand.exe', '', SW_HIDE, ewWaitUntilTerminated, R);
  Result := '';
end;
