; AstraTrade AI — Inno Setup 6 安装包脚本
;
; 前置条件：先执行 PyInstaller 打包，确认 dist\AstraTrade\AstraTrade.exe 存在。
; 编译命令（PowerShell）：
;   & "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" packaging\astra_trade.iss
; 产物：dist\AstraTrade-Setup-0.2.1-x64.exe
;
; AppVersion 必须与 src\astra_trade\__init__.py 的 __version__ 保持一致。

#define AppName "AstraTrade AI"
#define AppVersion "0.2.1"
#define AppExe "AstraTrade.exe"
#define AppPublisher "AstraTrade"
#define DistDir "..\dist\AstraTrade"

[Setup]
; AppId 固定不变，升级时才能识别为同一应用；改动会导致新旧版本并存。
AppId={{B7E1D3F4-5C2A-4E8B-9F61-2D7A4C1E9B30}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\AstraTrade
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 默认按当前用户安装，不弹 UAC；允许用户在向导中切换为所有用户安装。
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=AstraTrade-Setup-{#AppVersion}-x64
SetupIconFile=..\src\astra_trade\apps\desktop\assets\app_icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; 安装/卸载前请求关闭正在运行的 AstraTrade.exe（含 Agent/Worker 子进程）。
CloseApplications=yes
RestartApplications=no

[Languages]
; 若当前 Inno Setup 未附带简体中文语言文件，删除本段即回落为英文向导。
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; 升级时先清掉旧的依赖目录，避免 PyInstaller 旧文件残留。
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Comment: "启动 {#AppName}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"; Comment: "卸载 {#AppName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "启动 {#AppName}"; Flags: nowait postinstall skipifsilent

; 说明：
; 1. 安装器只安装程序文件；运行期数据与日志位于 %LOCALAPPDATA%\AstraTrade，卸载时保留。
; 2. 开机自启动不写入注册表 Run 项，由应用内设置或 AstraTrade.exe --install-autostart 管理。
; 3. Inno Setup 6.3 及以上可把 ArchitecturesAllowed / ArchitecturesInstallIn64BitMode
;    改为 x64compatible，以同时支持 ARM64 上的 x64 模拟运行。
