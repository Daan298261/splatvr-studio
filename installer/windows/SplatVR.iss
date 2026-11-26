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
Name: "{group}\SplatVR Studio"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B ""{app}\app\scripts\desktop.py"" --installed"; WorkingDir: "{app}"

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-B ""{app}\app\scripts\desktop.py"" --installed"; WorkingDir: "{app}"; Description: "Open SplatVR Studio"; Flags: nowait postinstall skipifsilent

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

// INST-02: Python may write bytecode next to installed modules (for example a manual
// run without -B). Remove only __pycache__ folders that hold nothing but .pyc files,
// then empty folders, so a same-build reinstall is not blocked and user files survive.
function OnlyBytecode(const Directory: String): Boolean;
var
  Item: TFindRec;
begin
  Result := True;
  if FindFirst(AddBackslash(Directory) + '*', Item) then
  begin
    try
      repeat
        if (Item.Name <> '.') and (Item.Name <> '..') then
          if ((Item.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0)
             or (CompareText(ExtractFileExt(Item.Name), '.pyc') <> 0) then
            Result := False;
      until not Result or not FindNext(Item);
    finally
      FindClose(Item);
    end;
  end;
end;

procedure RemoveBytecode(const Directory: String);
var
  Item: TFindRec;
  Child: String;
begin
  if FindFirst(AddBackslash(Directory) + '*', Item) then
  begin
    try
      repeat
        if (Item.Name <> '.') and (Item.Name <> '..')
           and ((Item.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0)
           and ((Item.Attributes and $400) = 0) then
        begin
          Child := AddBackslash(Directory) + Item.Name;
          if (CompareText(Item.Name, '__pycache__') = 0) and OnlyBytecode(Child) then
            DelTree(Child, True, True, False)
          else
            RemoveBytecode(Child);
        end;
      until not FindNext(Item);
    finally
      FindClose(Item);
    end;
  end;
  RemoveDir(Directory);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveBytecode(ExpandConstant('{app}'));
end;
