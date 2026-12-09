# 文献库 · LitLib

一个在本机运行的科研项目台和论文文献管理器。用项目台跟踪项目、结论、投稿和约定；用文献页从 INSPIRE-HEP 导入书目信息、整理条目和打开本地 PDF。macOS 使用 Swift / WebKit，Windows 使用 WebView2；两者共用 Python 后端和 SQLite 数据层。

## 安装与启动

**Windows 11 x64 便携版**：从 [最新 Release](https://github.com/YizhouLouisLu/litlib-app/releases/latest) 下载以 `-windows-x64.zip` 结尾的安装包，解压整个文件夹后双击 `LitLib.exe`。不需要另装 Python 或 .NET；如提示缺少 WebView2 Runtime，再按说明安装。详见 [Windows 版使用说明：安装、PDF 与数据、从 Mac 迁移、更新及 PowerShell 调用](windows/README.md)。下方其余安装步骤适用于 macOS。

**从 Release 下载（Apple Silicon）**：在 [最新 Release](../../releases/latest) 下载名称以 `-macos-arm64.zip` 结尾的安装包，解压后将「文献库.app」移入 `~/Applications`，然后打开。发布包使用 ad-hoc 签名，未经过 Apple 公证；如果 macOS 阻止打开，建议在本机从源码构建。应用运行需要 `/usr/bin/python3`（Python 3.8 或以上）；可通过 Xcode 命令行工具安装。

**从源码构建**：如尚未安装命令行工具，先运行 `xcode-select --install`。然后执行：

```sh
git clone https://github.com/YizhouLouisLu/litlib-app.git
cd litlib-app
./build-app.sh
open build
```

把 `build/文献库.app` 拖入 `~/Applications` 即可。构建包含 Apple Silicon 和 Intel 两种架构，部署目标为 macOS 12.0；本次只在 Apple Silicon 上验证，未在 Intel 或 macOS 12 实机验证。构建脚本不会安装应用或改动已有数据库。

## 放在外置硬盘上（便携）

把 `文献库.app` 和一个名为 `文献库数据` 的文件夹放在同一个文件夹里（例如外置硬盘上的 `文献库/`），任何一台 Mac 打开这份 app，用的都是那个文件夹里的数据库，不看这台 Mac 自己的设置。

1. 把 `文献库.app` 复制到外置硬盘，例如 `/Volumes/硬盘名/文献库/`，然后从那里打开。
2. 在文献页设置里点「数据文件夹 → 更改…」，在 app 旁边新建 `文献库数据` 文件夹，选「把现有数据移到这里」。文献库会复制数据库、核对条数，原库改名保留。
3. 退出后再从硬盘打开，数据文件夹旁会显示「便携」。PDF 文件夹如果也在这块硬盘上，会按相对位置记在 `文献库数据/portable.json` 里，换一台 Mac 也找得到。

每台 Mac 仍各自保留 AI 模型设置和日志；每天的备份写在 `文献库数据/backups/`，同时在这台 Mac 的 `~/Library/Application Support/litlib/backups/` 另存一份。别的 Mac 第一次打开时，需要已装 Xcode 命令行工具（`xcode-select --install`），并允许文献库访问可移除宗卷。推出硬盘前先退出文献库；不要让两台 Mac 同时打开同一份数据（例如通过网络共享这块硬盘）。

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

## PDF 阅读器

本版改动见 [更新说明](CHANGELOG.md)。

条目里点「打开」或「PDF」，PDF 在独立窗口的阅读器里打开；旁边的「系统阅读器」仍可用系统自带的 PDF 显示。阅读器基于内置的 [PDF.js](https://github.com/mozilla/pdf.js)（6.5.438，Apache-2.0，离线打包在 `server/static/pdfjs/`），Mac 和 Windows 版共用。

- **快捷键**：↑/↓ 滚动，空格/⇧空格翻一屏，←/→ 上一页/下一页，Home/End 或 ⌘↑/⌘↓ 到开头/结尾，G 跳页，⌘[ / ⌘]（或 ⌥←/⌥→）回跳/前进，⌘F 搜索、⌘G 下一处，+/−/0 缩放，O 目录，T 缩略图，N 笔记栏，? 查看全部。缩放请用不带 ⌘ 的 +/−/0 或触控板捏合：Mac 版菜单里的 ⌘+/⌘− 作用于主窗口。
- **跳转与回跳**：点文中的公式号、引用、章节或目录会跳过去，左下角出现「回到第 N 页」，可以连续回跳。鼠标停在这类链接上，会预览目标位置。
- **阅读位置**：每篇记住上次读到的页和位置，存在本机数据库（`reading` 表，不进 JSON 备份），条目详情里显示「读到 n/m 页」。
- **笔记**：笔记栏显示这篇的阅读状态、标签和笔记，可直接编辑。选中文字点「摘到笔记」，会追加为 `> 原文 [p.12]`；笔记里的 `[p.12]` 在阅读器和条目详情里都可点击，打开到那一页。若同一篇的笔记在别处改过，保存时会提示，不会悄悄覆盖。
- **关联本地 PDF**：文献详情「本地 PDF」一栏的「选择文件…」可以从这台电脑选一个 PDF，也可以直接把 PDF 拖到打开的文献页上。文件会复制到 PDF 文件夹的 `imported/` 子文件夹，按 texkey 命名（没有 texkey 时用原文件名）并自动关联；同名但内容不同的文件另起编号，不会覆盖，内容相同的直接关联已有文件。原文件留在原处。
- **方程卡**：选中公式点「建方程卡」，自动带上页码、arXiv 版本（从文件名推断）和同一行的式号，LaTeX 需要自己改写后保存，卡片出现在条目详情的方程卡里。

## 今日 arXiv 与 AI 模型（可选）

文献页左侧的「今日 arXiv」每天从 arXiv 取你关注分类的新论文（RSS，最多每 3 小时一次；应用关着时漏掉的日子，下次打开时用 arXiv API 补上，最多 7 天）。排序全部在本机完成：

- **必看**：作者在关注名单里；仅引用库内论文不再触发必看。
- **引用库内论文**：按 INSPIRE 已识别的引用，统计每篇候选引用了多少篇不同的库内论文，从多到少，每个订阅日最多 20 篇；同数按通常的相关度分数排序。不用零引用的论文补足名额，未入选的论文仍按其他规则显示。
- **相关**：命中关键词，和库里论文的标题、摘要相似，或可能和某个项目有关。
- **库内论文更新**：库里的论文在 arXiv 上出了新版本。
- 每篇都列出理由；“不相关”会让以后相似的论文排得靠后。一键收入文献库时，标签和项目会按最相似的库内论文预填。

默认不订阅；在「今日 arXiv」里点“开始订阅”。分类、关键词（`|` 写同义词，`*` 匹配词头）、关注作者和研究兴趣在“订阅设置”里改，存在库里，会随 JSON 备份一起导出。

**AI 模型**默认关闭。打开后可以给每天前 30 篇打分写理由（“AI 精排”，可设为每天自动运行），或给单篇生成速读卡。支持：

- **Codex CLI**（`codex exec`）、**Gemini CLI**（`gemini -p`）和 **Antigravity CLI**（`agy -p`）：可使用已登录的账号。Codex 也能用 ChatGPT 桌面 App 自带的那份。CLI 的工作目录是临时文件夹；Codex 用只读沙箱并默认不读用户配置，Gemini 用默认审批模式，Antigravity 启用 `--sandbox`（Windows 需用原生 `.exe`）。临时目录本身不等于文件隔离，只使用你信任的 CLI 和配置。
- **OpenAI 兼容 API**：OpenAI、DeepSeek、Kimi、通义、OpenRouter，以及本机的 Ollama / LM Studio。key 存在 macOS 钥匙串（Windows 用 DPAPI 加密文件），不进数据库和备份。

模型只返回评分、理由和速读卡；收进文献库、打标签都由你确认。每个任务旁边写明会发送什么：论文标题、作者、摘要，以及研究兴趣和项目名称；精排还包括分类、关键词和本机排序线索（可能含库内论文题名或引用标识）。项目目标要另外勾选。应用不会把 PDF、笔记、稿件文件或本地路径作为输入发送给模型。设置里可以看调用记录、设每日上限；相同输入命中缓存，不重复调用。App 启动的服务会保护 AI 设置、记录和调用接口；单独在回环地址运行 `server.py` 时，可从同一地址的浏览器页面使用，但不能设置可执行文件路径。

## 科研 Agent（桌面 App）

「项目台」和「文献库」右下角共用同一个科研 Agent。拖动小圆按钮可移位，点击打开浮动对话框，不用离开当前页面。两页共享当前窗口的对话、按钮位置和快捷键。在浮框「设置」录入新组合键，或禁用、恢复默认：macOS `⌘⇧Y`，Windows `Ctrl+Shift+Y`。快捷键仅在 App 窗口内生效。

对话可以用「AI 模型」里配置的任何模型：本机的 Codex / Gemini / Antigravity CLI，或 OpenAI 兼容接口（包括本机模型）。本机 CLI 每轮都要重新启动，回答通常要几十秒。对某个模型第一次发送时，浮框会说明发送范围并请你确认，之后记住；可在浮框「设置」里撤销。Enter 发送，Shift+Enter 换行。查询只发送有限的匹配条目；笔记、项目目标、待办和核查字段片段要另行勾选。应用不读取 PDF、系统目录或凭据来回答对话。对话不会写入数据库；模型服务商可能有自己的留存政策。

- **直接执行**：能从原话唯一确定目标和操作时，不经过模型。例如 `把 2501.01234 标为已读`、`给 2501.01234 加标签「引力波」`、`把 2501.01234 归入项目「我的项目」`、`收录 2501.01234`（须已在本地 arXiv 列表）。打开项目详情时可说 `把当前项目的阶段设为「推导」` 或 `给这个项目加待办「复核方程 (8)」`。也可按精确 ID 使用 `/更新 papers ID {"notes":"新笔记"}` 和 `/新建 projects ID {"name":"项目名称"}`。
- **对话历史**：对话会自动保存，重新打开 App 后接着上一段继续。浮框顶部的时钟按钮列出最近 60 段对话，可以切换、删除或清空。历史只存在这台电脑的文献库数据库里，不进 JSON 备份；在浮框「设置」里可以关闭保存。
- **找没有某字段的条目**：Agent 查询时可用 `missing:tags` 这类条件，例如“给没有标签的论文建议标签”会直接找出没有标签的论文（每次最多 30 条）。
- **先预览**：模糊匹配、模型建议、批量写入和删除。预览展示条目与字段的变化；确认前不写入。预览后若数据已变化，整批不执行，需要重新生成计划。
- 支持查询和操作论文、项目、论证、子项、公式、稿件和约定，以及今日 arXiv 里的稍后读、不相关和收录。Agent 的查询在本机对整个库执行：可按条件（如 `missing:tags`、`notag:领域/`、`project:名称`、`depth:unread`、`year>=2020`）一次列出全部匹配条目、计数或取标签词表，最多连查三轮。Agent 认得两处“待处理”：文献库右侧待处理栏的同一套规则（收件箱、未核对 INSPIRE、项目内待读、缺 PDF、稿件缺引用键，条件 `queue:any` 等），以及今日 arXiv 里所有日期尚未处理的条目（`state:open`）。改动可以逐篇给出，也可以用一条批量规则（加/去标签、归入项目、设字段）作用于所有匹配条目；服务端按当前数据展开成逐条预览，一次最多 600 条，确认后整批写入。不提供 Shell、任意 SQL、外部文件操作、备份恢复或应用设置修改。

## 检查更新

从 **1.2.0** 起，文献库在启动后后台检查 GitHub 正式发布，开启期间最多每 24 小时自动检查一次。发现新版时会提示并提供发布页链接，**不会自动下载或安装**。更新检查只查询本仓库的公开版本，不发送文献、PDF 或本地路径。

在菜单「文献库 → 检查更新…」可立即检查；取消勾选「自动检查更新」可关闭后台检查。旧版本需要先手动下载安装一次才能获得此功能。替换应用前请退出旧版；不要移动或删除独立的数据目录。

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
/usr/bin/python3 tests/feed_ai.py   # 每日 arXiv 与 AI 调用：离线，用假的 CLI
/usr/bin/python3 tests/reader.py    # PDF 阅读器的服务端：页面、PDF.js 资源、阅读位置、摘录和方程卡
/usr/bin/python3 tests/pdf_upload.py      # 从电脑选 PDF：复制到 PDF 文件夹、不覆盖、拒绝非 PDF
/usr/bin/python3 tests/portable_library.py  # 便携模式：app 旁边的数据文件夹，两台 Mac 共用
/usr/bin/python3 tests/agent.py     # 科研 Agent
```

测试使用隔离的临时库与随机回环端口，不访问 INSPIRE/arXiv，也不接触已有文献库。内置 MathJax 的许可证见 [server/static/mathjax/LICENSE](server/static/mathjax/LICENSE)。

在 macOS 上可运行 `LITLIB_TEST_WEBKIT=1 /usr/bin/python3 tests/smoke.py`，额外用 WebKit 检查启动和手动导入，以及不同窗口宽度下项目卡片与横向滚动条的布局。

如需单独测试更新检查，可执行：

```sh
mkdir -p build
xcrun swiftc -parse-as-library app/GitHubUpdateChecker.swift tests/update_check.swift -o build/update-check
build/update-check           # 离线测试
build/update-check --live    # 同时检查 GitHub 的实际发布
```
