; Inno Setup script for Manamon 1 NVGT (built by tools/make_release.py, which passes
; /DAppVersion=... /DSourceDir=... /DOutputDir=...).
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{7B6C2E4A-9D3F-4C1B-A8E2-5F0D6C3B9A11}
AppName=Manamon 1 NVGT
AppVersion={#AppVersion}
AppVerName=Manamon 1 NVGT {#AppVersion}
AppPublisher=Matt Curtis Productions (independent NVGT port; Manamon 1 by Aaron Baker, VGStorm)
DefaultDirName={autopf}\Manamon 1 NVGT
DefaultGroupName=Manamon 1 NVGT
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename=Manamon1-NVGT-setup-v{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableWelcomePage=no
InfoBeforeFile={#SourceDir}\README.txt
UninstallDisplayName=Manamon 1 NVGT
UninstallDisplayIcon={app}\manamon1.exe

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Manamon 1 NVGT"; Filename: "{app}\manamon1.exe"; WorkingDir: "{app}"
Name: "{group}\Manamon Server Manager"; Filename: "{app}\Server\Manamon Server Manager.exe"; WorkingDir: "{app}\Server"
Name: "{group}\Read me"; Filename: "{app}\README.txt"
Name: "{group}\Uninstall Manamon 1 NVGT"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Manamon 1 NVGT"; Filename: "{app}\manamon1.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\manamon1.exe"; Description: "Start Manamon 1 NVGT"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
