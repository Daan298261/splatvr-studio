#ifndef Stage
  #error "Pass the verified staging directory as /DStage"
#endif
#ifndef BuildId
  #error "Pass the installation identity as /DBuildId"
#endif

[Setup]
AppId=SplatVRStudio-{#BuildId}
AppName=SplatVR Studio
AppVersion=0.1.0
AppVerName=SplatVR Studio 0.1.0 (local preview)
DefaultDirName={localappdata}\Programs\SplatVR Studio {#BuildId}
DisableProgramGroupPage=yes
DisableDirPage=yes
UsePreviousAppDir=no
DefaultGroupName=SplatVR Studio {#BuildId}
UninstallDisplayName=SplatVR Studio ({#BuildId})
UninstallDisplayIcon={app}\runtime\pythonw.exe
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/fast
SolidCompression=yes
OutputBaseFilename=SplatVR-Studio-0.1.0-win-x64-Setup
WizardStyle=modern
LicenseFile={#Stage}\backend\engines\colmap\licenses\cuda-runtime-components\0-LICENSE
CloseApplications=no
RestartApplications=no

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\SplatVR Studio"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B ""{app}\app\scripts\desktop.py"" --upstream ""{app}\backend"""; WorkingDir: "{app}"

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B ""{app}\app\scripts\desktop.py"" --upstream ""{app}\backend"""; WorkingDir: "{app}"; Description: "Open SplatVR Studio"; Flags: nowait postinstall skipifsilent

[Code]
function LocalDriveType(const Root: String): Cardinal;
  external 'GetDriveTypeW@kernel32.dll stdcall';
function FileAttributes(const Name: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function OrdinaryLocalPath(const Path: String): Boolean;
var
  Current: String;
  Attributes: Cardinal;
begin
  Result := False;
  if LocalDriveType(AddBackslash(ExtractFileDrive(Path))) <> 3 then
    Exit;
  Current := Path;
  while Length(Current) > 3 do
  begin
    Attributes := FileAttributes(Current);
    if (Attributes <> $FFFFFFFF) and ((Attributes and $400) <> 0) then
      Exit;
    Current := ExtractFileDir(Current);
  end;
  Result := True;
end;

function DirectoryHasEntries(const Directory: String): Boolean;
var
  Item: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(Directory) + '*', Item) then
  begin
    try
      repeat
        Result := (Item.Name <> '.') and (Item.Name <> '..');
      until Result or not FindNext(Item);
    finally
      FindClose(Item);
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Destination: String;
begin
  Result := '';
  Destination := ExpandConstant('{app}');
  if (CompareText(Destination, ExpandConstant('{localappdata}\Programs\SplatVR Studio {#BuildId}')) <> 0)
     or not OrdinaryLocalPath(Destination) then
    Result := 'This build must use its default local installation folder.'
  else if RegKeyExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\SplatVRStudio-{#BuildId}_is1') then
    Result := 'This SplatVR build is already installed. Uninstall it before installing the same build.'
  else if DirectoryHasEntries(Destination) then
    Result := 'The local application folder is occupied. Keep your case projects in a separate folder.';
end;
