#ifndef Version
  #error Supply /DVersion.
#endif
#ifndef Payload
  #error Supply /DPayload.
#endif
#ifndef Output
  #error Supply /DOutput.
#endif

[Setup]
#ifdef TestBuild
AppId={{FF9E43B8-56BE-4A1D-9CBB-04EEED076B76}
Uninstallable=no
#else
AppId={{C43631C6-CA9D-449F-B89B-E796556D22B9}
Uninstallable=not StagingUpdate
#endif
AppName=RampPilot
AppVersion={#Version}
AppPublisher=RampPilot
DefaultDirName={localappdata}\Programs\RampPilot
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
CloseApplications=no
OutputDir={#Output}
OutputBaseFilename=RampPilot-{#Version}-Windows-x64-Setup
SetupIconFile={#Payload}\frontend\dist\ramppilot.ico
UninstallDisplayIcon={app}\ramppilot.ico
Compression=lzma2
SolidCompression=yes

[Files]
Source: "{#SourcePath}\Open RampPilot.vbs"; DestDir: "{app}"; Flags: ignoreversion; Check: not StagingUpdate
Source: "{#Payload}\frontend\dist\ramppilot.ico"; DestDir: "{app}"; Flags: ignoreversion; Check: not StagingUpdate
Source: "{#Payload}\*"; DestDir: "{app}\versions\{#Version}"; Flags: ignoreversion recursesubdirs createallsubdirs

#ifndef TestBuild
[Icons]
Name: "{autoprograms}\RampPilot"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\Open RampPilot.vbs"""; IconFilename: "{app}\ramppilot.ico"; Check: not StagingUpdate
Name: "{autodesktop}\RampPilot"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\Open RampPilot.vbs"""; IconFilename: "{app}\ramppilot.ico"; Check: not StagingUpdate

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\Open RampPilot.vbs"""; Description: "Open RampPilot"; Flags: nowait postinstall skipifsilent; Check: not StagingUpdate
#endif

[Code]
function StagingUpdate: Boolean;
var
  Index: Integer;
begin
  Result := False;
  for Index := 1 to ParamCount do
    if CompareText(ParamStr(Index), '/RAMPPILOTSTAGE') = 0 then
      Result := True;
end;

function InitializeSetup: Boolean;
begin
  Result := StagingUpdate or not CheckForMutexes('Local\RampPilotDesktopRuntime');
  if not Result then
    SuppressibleMsgBox('RampPilot is running. Use Update now inside RampPilot.', mbError, MB_OK, IDOK);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if StagingUpdate and not FileExists(ExpandConstant('{app}\current.txt')) then
    Result := 'The existing RampPilot installation could not be found.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not StagingUpdate then
    if not SaveStringToFile(ExpandConstant('{app}\current.txt'), '{#Version}', False) then
      RaiseException('Could not save the RampPilot installed version.');
end;
