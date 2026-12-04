# 文献库 · Windows 11 x64 使用说明

## 下载安装

1. 打开 [GitHub Releases](https://github.com/YizhouLouisLu/litlib-app/releases/latest)，在 **Assets** 下载 `litlib-*-windows-x64.zip`，不要选 `Source code` 或 macOS 安装包。
2. 右键 ZIP，选「全部解压缩」，进入解压后的 `LitLib` 文件夹，双击 **`LitLib.exe`**。请保留整个文件夹，不能只复制 EXE；`backend` 和旁边的 DLL 都是程序的一部分。
3. 便携版自带 Python 和 .NET，不需要另外安装。若提示缺少 **Microsoft Edge WebView2 Runtime**，请从 [Microsoft 下载 Evergreen Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/#download)。Windows 程序目前未签名；请只从本仓库的 Release 下载。可在下载目录运行 PowerShell 的 `Get-FileHash -Algorithm SHA256 .\litlib-*-windows-x64.zip`，并按文件名核对发布页的 SHA-256。

本包面向 Windows 11 x64；启动、备份导入、PDF 窗口、更新查询和退出已在 GitHub Actions 的 Windows Server 2025 x64 环境测试。未在个人 Windows 11 设备上实机验证，也未提供 ARM64 原生包。

## 日常使用

- 启动后默认打开「科研项目台」。通过「导航 → 文献库」或侧栏切换到论文库；在文献页可用 arXiv 号、DOI 或 INSPIRE 链接检索，也可导入 BibTeX。
- 通过「文献库 → 设置 PDF 文件夹…」选择论文目录。条目关联的是**相对于该目录的路径**；在条目里点「打开」即可在独立窗口查看 PDF。
- 默认数据目录是 `%LOCALAPPDATA%\LitLib`，与程序解压目录分开。可用「文献库 → 打开数据目录」查看。默认数据库为 `litlib.sqlite`，默认 PDF 子目录为 `pdfs`，启动日志为 `litlib.log`。如果在网页设置里选了其他数据目录，数据库会用你选的目录。

## 从 Mac 或旧电脑迁移

1. 在旧电脑的文献页打开「服务器与备份 → 下载完整备份（JSON）」。
2. 把 JSON 和论文 PDF 文件夹复制到 Windows。**JSON 不包含 PDF 文件**，也不会把 Mac 的绝对路径转换成 Windows 路径。尽量保留 PDF 文件夹内部的子目录结构。
3. 在 Windows 文献库选择「文献库 → 从 JSON 备份导入…」。导入是合并，可能覆盖同 ID 的记录；目标库已有内容时，先导出一份目标库的备份。
4. 用「设置 PDF 文件夹…」选择复制来的文件夹，再打开一条文献确认 PDF 关联正常。若文件改名或目录结构变了，可在文献详情重新关联。

## 更新和常见问题

| 情况 | 操作 |
| --- | --- |
| 检查新版 | 点「文献库 → 检查更新…」，或保留「自动检查更新」的勾选。发现新版时会提示，可选择打开 GitHub 发布页；不会自动下载安装。 |
| 手动升级 | 退出旧版，解压新版到一个新目录，再启动新目录里的 `LitLib.exe`。不要删除 `%LOCALAPPDATA%\LitLib`；替换程序目录不会清空独立保存的数据库。 |
| 窗口提示服务启动失败 | 先确认没有重复启动文献库，也没有其他服务占用 `127.0.0.1:8787`。可在 PowerShell 运行 `Get-NetTCPConnection -State Listen -LocalPort 8787` 查看占用进程。不要随意结束不认识的进程。 |
| PDF 打不开 | 检查 PDF 文件夹是否正确、文件是否已下载到本机、条目记录的相对路径是否仍有效。 |

## 给 AI 和脚本使用

应用打开时，同一台 Windows 电脑上的 AI 或脚本可以调用本地 HTTP 接口，不需要登录 GitHub，也不需要直接读写 SQLite。先在 PowerShell 验证服务在线：

```powershell
$base = 'http://127.0.0.1:8787'
Invoke-RestMethod -Uri "$base/api/rev"
```

添加一篇公开论文的例子（**会写入当前库**）：

```powershell
$body = @{ ids = @('1602.03837') } | ConvertTo-Json
$result = Invoke-RestMethod -Method Post -Uri "$base/api/add" `
    -Headers @{ 'X-Litlib' = '1' } -ContentType 'application/json' -Body $body
$result.results | Select-Object input, status, title
```

应用关闭时，可以在解压目录运行随包 CLI：

```powershell
$env:LITLIB_DATA = Join-Path $env:LOCALAPPDATA 'LitLib'
.\backend\litlib-server.exe --projects --json
```

保留 `LITLIB_DATA`，否则 CLI 不一定访问 App 的数据库。完整参数、返回状态和访问边界见 [AGENTS.md](../AGENTS.md)（安装包内也有一份）。

## 从源码构建

需要 Windows x64、Python 3.12、.NET 10 SDK 和 PowerShell 7。在仓库根目录执行 `pwsh -File windows/build.ps1`，安装包生成在 `dist\windows`。构建不需要管理员权限，也不会改动现有文献库。
