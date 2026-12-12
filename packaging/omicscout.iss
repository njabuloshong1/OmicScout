; Inno Setup script for the OmicScout Windows installer.
; Built by GitHub Actions after PyInstaller: iscc /DAppVersion=0.3.1 packaging\omicscout.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E1C2F3A-8B4D-4E7A-9C51-0F2B7D9A4E11}
AppName=OmicScout
AppVersion={#AppVersion}
AppPublisher=Njabulo Sinethemba Shongwe
AppPublisherURL=https://github.com/njabuloshong1/OmicScout
DefaultDirName={localappdata}\Programs\OmicScout
DefaultGroupName=OmicScout
DisableProgramGroupPage=yes
; Installs for the current user only, so no administrator rights are needed.
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=OmicScout-Setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\OmicScout.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\OmicScout\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\OmicScout"; Filename: "{app}\OmicScout.exe"
Name: "{group}\Uninstall OmicScout"; Filename: "{uninstallexe}"
Name: "{userdesktop}\OmicScout"; Filename: "{app}\OmicScout.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\OmicScout.exe"; Description: "Open OmicScout now"; Flags: nowait postinstall skipifsilent
