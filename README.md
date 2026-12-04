# 文献库 · LitLib

一个在本机运行的科研项目台和论文文献管理器。用项目台跟踪项目、结论、投稿和约定；用文献页从 INSPIRE-HEP 导入书目信息、整理条目和打开本地 PDF。macOS 应用用 Swift / WebKit 显示界面，Python 本地服务用 SQLite 保存数据。

## 安装与启动

**从 Release 下载（Apple Silicon）**：在 [v1.1.1 Release](../../releases/tag/v1.1.1) 下载 `litlib-1.1.1-macos-arm64.zip`，解压后将「文献库.app」移入 `~/Applications`，然后打开。发布包使用 ad-hoc 签名，未经过 Apple 公证；如果 macOS 阻止打开，建议在本机从源码构建。应用运行需要 `/usr/bin/python3`（Python 3.8 或以上）；可通过 Xcode 命令行工具安装。

**从源码构建**：如尚未安装命令行工具，先运行 `xcode-select --install`。然后执行：

```sh
git clone https://github.com/YizhouLouisLu/litlib-app.git
cd litlib-app
./build-app.sh
open build
```

把 `build/文献库.app` 拖入 `~/Applications` 即可。构建使用本机架构，部署目标为 macOS 12.0；本次只在 Apple Silicon 上验证，未在 Intel 或 macOS 12 实机验证。构建脚本不会安装应用或改动已有数据库。

## 日常使用

1. **新建项目。** 打开应用后进入「科研项目台」，点击左侧「新建项目」。项目台也可在本机浏览器访问 `http://127.0.0.1:8787/`。
2. **添加论文。** 点击左侧「文献库」进入文献页（`/library`），用 arXiv 号、DOI 或 INSPIRE 链接检索，也可以导入 BibTeX。书目信息与 PDF 分开管理。
3. **关联本地 PDF。** 菜单「文献库 → 设置 PDF 文件夹…」（`⌘,`）可选择现有 PDF 文件夹；也可在「文献库」页面的设置里配置数据及 PDF 目录。
4. **备份。** 在文献页「服务器与备份」下载完整 JSON 备份。JSON 是库记录备份，不包含 PDF 文件本身；请另行备份 PDF 文件夹。恢复时先关闭应用，再在源码目录执行：
   ```sh
   LITLIB_DATA="$HOME/Library/Application Support/litlib" \
     /usr/bin/python3 server/server.py --import /path/to/backup.json
   ```
   该命令合并备份，已存在的同 ID 记录可能被覆盖；导入前先备份当前库。

默认数据目录为 `~/Library/Application Support/litlib/`，日志为 `~/Library/Logs/litlib.log`。初始库不附带个人资料、PDF 或稿件方程数据。应用默认只监听 `127.0.0.1:8787`；若端口已有另一个文献库服务，应用可能接入该服务。写入前先确认目标是你预期的库。

## 让 AI 调用

打开应用后，**有本机终端权限的 AI 或自动化脚本**可以调用同一个本地服务，不需要直接操作 SQLite。下面的例子会往当前库添加一篇公开论文（已存在时更新元数据）：

```sh
curl -fsS --max-time 35 http://127.0.0.1:8787/api/add \
  -H 'Content-Type: application/json' \
  -H 'X-Litlib: 1' \
  --data '{"ids":["1602.03837"]}'
```

应用关闭时也能使用 Python CLI。文献库**不是 MCP 服务**，远程 AI 无法直接访问这台 Mac 的 `127.0.0.1`。完整用法、项目参数、返回状态和数据访问边界见 **[AI / Agent 调用说明（AGENTS.md）](AGENTS.md)**；这份说明也随应用打包在 `文献库.app/Contents/Resources/AGENTS.md`。

## 开发与测试

```sh
/usr/bin/python3 tests/smoke.py
```

测试使用隔离的临时库与随机回环端口，不访问 INSPIRE/arXiv，也不接触已有文献库。内置 MathJax 的许可证见 [server/static/mathjax/LICENSE](server/static/mathjax/LICENSE)。

在 macOS 上可运行 `LITLIB_TEST_WEBKIT=1 /usr/bin/python3 tests/smoke.py`，额外用 WebKit 检查空库启动时不弹出导入对话框，以及手动导入入口仍能打开。
