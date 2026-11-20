#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define Stage "..\build\stage"

[Setup]
AppId={{AA231959-6316-4B11-A675-7C4E5A8718C5}
AppName=StemDeck
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\StemDeck
DefaultGroupName=StemDeck
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\dist
OutputBaseFilename=StemDeck-{#AppVersion}-Setup
SetupIconFile=..\assets\stemdeck.ico
UninstallDisplayIcon={app}\StemDeck.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableWelcomePage=no
AppMutex=Local\StemDeck.Running
CloseApplications=no
UninstallLogMode=append
InfoBeforeFile=install-info.txt

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\build\MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

[Icons]
Name: "{group}\StemDeck"; Filename: "{app}\StemDeck.exe"; WorkingDir: "{app}"; AppUserModelID: "StemDeck.Desktop"
Name: "{autodesktop}\StemDeck"; Filename: "{app}\StemDeck.exe"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: "StemDeck.Desktop"

[Run]
Filename: "{app}\StemDeck.exe"; Description: "{cm:LaunchProgram,StemDeck}"; Flags: nowait postinstall skipifsilent; Check: EnvironmentReady

[UninstallDelete]
; Only generated runtime files. User data and shared model caches are deliberately retained.
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\backend\__pycache__"

[Code]
var
  Ready: Boolean;
  RuntimeProgress: TOutputProgressWizardPage;
  RuntimeLog: String;

function SetEnvironmentVariable(Name, Value: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

function EnvironmentReady: Boolean;
begin
  Result := Ready;
end;

function HasWebView2: Boolean;
var
  Version: String;
  Key: String;
begin
  Key := 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := (RegQueryStringValue(HKLM32, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'));
  if not Result then
    Result := (RegQueryStringValue(HKCU, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'));
end;

procedure LogRuntime(const S: String; const Error, FirstLine: Boolean);
begin
  Log(S);
  SaveStringToFile(RuntimeLog, S + #13#10, True);
  RuntimeProgress.SetText('Python 3.12 と音声処理ライブラリを準備しています。数GBをダウンロードする場合があります。', S);
end;

procedure InitializeWizard;
begin
  RuntimeProgress := CreateOutputProgressPage('実行環境の準備', '初回は数分かかります。ネット接続を維持してください。');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and not Ready then begin
    WizardForm.FinishedHeadingLabel.Caption := 'セットアップは完了していません';
    WizardForm.FinishedLabel.Caption := '実行環境の準備に失敗しました。ネット接続と空き容量を確認し、インストーラーを再実行してください。' + #13#10 + 'ログ: ' + RuntimeLog;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
  Started: Boolean;
begin
  if CurStep <> ssPostInstall then Exit;
  RuntimeLog := ExpandConstant('{localappdata}\StemDeck\logs\install.log');
  if not ForceDirectories(ExtractFileDir(RuntimeLog)) then
    RaiseException('ログフォルダーを作成できません: ' + ExtractFileDir(RuntimeLog));
  SaveStringToFile(RuntimeLog, '', False);
  RuntimeProgress.Show;
  try
    if not HasWebView2 then begin
      RuntimeProgress.SetText('Microsoft Edge WebView2 Runtime を準備しています。', '');
      ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
      Started := ExecAndLogOutput(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_SHOWNORMAL, ewWaitUntilTerminated, Code, @LogRuntime);
      if not Started or (Code <> 0) or not HasWebView2 then
        RaiseException('WebView2 の準備に失敗しました。ログ: ' + RuntimeLog);
    end;
    if not SetEnvironmentVariable('UV_PYTHON_INSTALL_DIR', ExpandConstant('{app}\python')) or
       not SetEnvironmentVariable('UV_PROJECT_ENVIRONMENT', ExpandConstant('{app}\.venv')) or
       not SetEnvironmentVariable('UV_PYTHON_INSTALL_REGISTRY', '0') or
       not SetEnvironmentVariable('UV_PYTHON_INSTALL_BIN', '0') then
      RaiseException('Python の配置先を設定できません。');
    RuntimeProgress.SetText('Python 3.12 と音声処理ライブラリを準備しています。', '');
    Started := ExecAndLogOutput(ExpandConstant('{app}\uv.exe'),
      'sync --project "' + ExpandConstant('{app}') + '" --python 3.12 --managed-python --frozen --no-dev --no-progress',
      ExpandConstant('{app}'), SW_SHOWNORMAL, ewWaitUntilTerminated, Code, @LogRuntime);
    if not Started or (Code <> 0) then
      RaiseException('実行環境の準備に失敗しました。ネット接続と空き容量を確認し、インストーラーを再実行してください。ログ: ' + RuntimeLog);
    Ready := True;
  finally
    RuntimeProgress.Hide;
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if Ready then Result := 0 else Result := 1;
end;
