# 文献库 · Windows 11 x64

1. 从 GitHub Releases 下载 `litlib-*-windows-x64.zip`。
2. 解压整个 `LitLib` 文件夹，在里面双击 `LitLib.exe`。不要只复制一个 EXE，`backend` 和其余 DLL 也需要保留。
3. 不用另装 Python 或 .NET。应用依赖系统的 Microsoft Edge WebView2 Runtime；缺少时请从 Microsoft 安装 [Evergreen Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/#download)。首次运行未签名的包时，Windows 可能显示发布者警告；请确认下载来自本项目正式发布。

数据库、PDF 默认目录、配置和日志保存在 `%LOCALAPPDATA%\LitLib`，不在解压目录旁边。可从菜单「文献库 → 设置 PDF 文件夹…」选择已有论文目录。应用只监听 `127.0.0.1:8787`；如果端口被占用，退出旧服务后再打开。退出 App 会关闭它启动的本地服务。

从 Mac 迁移：在旧机的文献页「服务器与备份」导出 JSON，在 Windows 菜单选择「从 JSON 备份导入…」。JSON 不含 PDF；请单独复制 PDF 文件，再设置文件夹。导入是合并操作，同 ID 可能覆盖。菜单可手动检查更新或关闭后台检查；发现新版不会自动安装。

AI 可在同一台电脑上调用 `http://127.0.0.1:8787` 的 HTTP 接口，见随包 `AGENTS.md`。Windows 包内的 CLI 是 `backend\litlib-server.exe`；CLI 示例（请在解压目录执行）：

```powershell
$env:LITLIB_DATA = Join-Path $env:LOCALAPPDATA 'LitLib'
.\backend\litlib-server.exe --projects --json
```

从源码构建需 Windows x64、Python 3.12、.NET 10 SDK 和 PowerShell 7。仓库根目录执行 `pwsh -File windows/build.ps1`。无需管理员权限，构建不会改动正在使用的数据。
