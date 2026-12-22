#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId=Moonstem.Moonstem
AppName=MoonStem
AppVersion={#AppVersion}
AppPublisher=MoonStem
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DefaultDirName={autopf}\Moonstem
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ChangesEnvironment=yes
SetupIconFile=assets\icons\moonstem.ico
UninstallDisplayIcon={app}\moonstem.exe
SourceDir={#SourcePath}..\..
OutputDir=build
OutputBaseFilename=moonstem-windows-x64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "build\moonstem.dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{commonprograms}\MoonStem"; Filename: "{app}\moonstem.exe"; WorkingDir: "{app}"; IconFilename: "{app}\moonstem.exe"

[Code]
const
  EnvironmentKey = 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment';
  InstallerKey = 'Software\Moonstem\Installer';

function SamePathEntry(Entry, Folder: String): Boolean;
begin
  Entry := Trim(Entry);
  if Length(Entry) >= 2 then
  begin
    if (Entry[1] = '"') and (Entry[Length(Entry)] = '"') then
      Entry := Copy(Entry, 2, Length(Entry) - 2);
  end;
  Result := CompareText(RemoveBackslash(Entry), RemoveBackslash(Folder)) = 0;
end;

function FindPathEntry(PathValue, Folder: String; var First, Count: Integer): Boolean;
var
  Search: String;
  Start, Index: Integer;
begin
  Result := False;
  Search := PathValue + ';';
  Start := 1;
  for Index := 1 to Length(Search) do
  begin
    if Search[Index] = ';' then
    begin
      if SamePathEntry(Copy(Search, Start, Index - Start), Folder) then
      begin
        First := Start;
        Count := Index - Start;
        if Start > 1 then
        begin
          First := Start - 1;
          Count := Count + 1;
        end
        else if Index <= Length(PathValue) then
          Count := Count + 1;
        Result := True;
      end;
      Start := Index + 1;
    end;
  end;
end;

function ReadMachinePath(var PathValue: String): Boolean;
begin
  PathValue := '';
  Result := RegQueryStringValue(HKLM, EnvironmentKey, 'Path', PathValue);
  if not Result then
    Result := not RegValueExists(HKLM, EnvironmentKey, 'Path');
end;

procedure AddMoonstemToPath;
var
  PathValue, Folder: String;
  First, Count: Integer;
begin
  Folder := ExpandConstant('{app}');
  if not ReadMachinePath(PathValue) then
    RaiseException('Could not read the system PATH.');

  if FindPathEntry(PathValue, Folder, First, Count) then
    Exit;

  if PathValue <> '' then
    PathValue := PathValue + ';';

  { Record ownership so uninstall leaves a pre-existing PATH entry alone. }
  if not RegWriteStringValue(HKLM, InstallerKey, 'OwnedPath', Folder) then
    RaiseException('Could not record the MoonStem PATH entry.');

  if not RegWriteExpandStringValue(HKLM, EnvironmentKey, 'Path', PathValue + Folder) then
  begin
    RegDeleteValue(HKLM, InstallerKey, 'OwnedPath');
    RaiseException('Could not add MoonStem to the system PATH.');
  end;
end;

procedure RemoveMoonstemFromPath;
var
  PathValue, Folder: String;
  First, Count: Integer;
begin
  if not RegQueryStringValue(HKLM, InstallerKey, 'OwnedPath', Folder) then
    Exit;
  if not SamePathEntry(Folder, ExpandConstant('{app}')) then
    Exit;
  if not ReadMachinePath(PathValue) then
    RaiseException('Could not read the system PATH.');

  if FindPathEntry(PathValue, Folder, First, Count) then
  begin
    Delete(PathValue, First, Count);
    if not RegWriteExpandStringValue(HKLM, EnvironmentKey, 'Path', PathValue) then
      RaiseException('Could not remove MoonStem from the system PATH.');
  end;
  RegDeleteValue(HKLM, InstallerKey, 'OwnedPath');
  RegDeleteKeyIfEmpty(HKLM, InstallerKey);
  RegDeleteKeyIfEmpty(HKLM, 'Software\Moonstem');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    AddMoonstemToPath;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveMoonstemFromPath;
end;
