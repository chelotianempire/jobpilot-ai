; JobPilot AI - Inno Setup installer script (v1.1.49)
; Build:  ISCC.exe installer\JobPilotAI.iss
; Expects the PyInstaller build at ..\dist\JobPilotAI.exe
; (pyinstaller --onefile --windowed --name JobPilotAI --add-data "static;static" --hidden-import pymupdf --hidden-import docx main.py)

#define AppName "JobPilot AI"
#define AppVersion "1.1.49"
#define AppExe "JobPilotAI.exe"

[Setup]
AppId={{8E4B1C7A-2F6D-4E5A-9B31-A1B2C3D4E5F6}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=JobPilot AI
DefaultDirName={localappdata}\JobPilotAI
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
CloseApplications=force
OutputDir=..\release
OutputBaseFilename=JobPilotAI-v{#AppVersion}-Setup
MinVersion=10.0
SetupIconFile=jobpilot.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}
InfoBeforeFile=..\START-HERE.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: checkedonce

[Files]
Source: "..\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\START-HERE.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  MsgResult: Integer;
begin
  { Offer to remove the data folder too. Skipped during silent runs —
    including the silent old-version uninstall Inno performs as part of an
    in-place upgrade — so upgrades can never wipe a user's data. }
  if (CurUninstallStep = usPostUninstall) and (not WizardSilent) then
  begin
    MsgResult := MsgBox('Also delete your JobPilot data (profile, CVs, applications and stored credentials) in ' + ExpandConstant('{app}\data') + '?' + #13#10#13#10 + 'Choose No to keep it for a future reinstall.', mbConfirmation, MB_YESNO);
    if MsgResult = IDYES then
      DelTree(ExpandConstant('{app}\data'), True, True, True);
  end;
end;
