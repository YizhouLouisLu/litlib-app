# LitLib：给 AI 和自动化脚本的调用说明

LitLib 是本机文献库。需要在**运行应用的同一台机器**上执行命令；不提供 MCP、云端 API 或 AI 密钥。通常应用运行时优先走 HTTP，应用关闭时用 CLI。不要为远端 AI 将本地服务暴露到公网。

## 调用约定

- 先取得用户授权再写入；仅按要求读、添加和归类。不要代替用户批量删除、覆盖、导出或上传数据库，也不要默认发送论文 PDF、笔记、未发表稿件、令牌或本地路径。
- 添加前先确认连到预期的库。应用有时会接入已占用 8787 端口的另一个 LitLib 实例。读取 `GET /api/info` 可在本机检查 `version`、`auth` 和数据目录；不要把其中的路径复制到外部服务。不要用全库导出来做健康检查。
- 用 arXiv、DOI、INSPIRE 文献链接或可识别的 INSPIRE texkey。添加会向 INSPIRE 发送相应查询并保存书目信息；新条目可能依据设置自动下载 arXiv PDF。添加不等于论文已读或已验证。不要凭猜测构造标识符。
- 项目必须已存在。优先用项目 ID；没有明确项目时省略 `project`。文献库不记录阅读状态。

## HTTP：应用已打开

```sh
BASE=http://127.0.0.1:8787
curl -fsS --max-time 5 "$BASE/api/rev"
```

`GET /api/rev` 返回 `rev`；如果 `warn` 非空，说明配置的数据目录不可用，遇到这种情况应先停止写入。要添加论文，使用：

```sh
curl -fsS --max-time 35 "$BASE/api/add" \
  -H 'Content-Type: application/json' \
  -H 'X-Litlib: 1' \
  --data '{"ids":["1602.03837"]}'
```

参数：

| 字段 | 说明 |
| --- | --- |
| `ids` | 必填。建议传 JSON 字符串数组，每次最多 50 个；批量请求要留出更长的超时。 |
| `project` | 可选。已存在的项目 ID 或名称。例如 `"project":"my-project"`。 |

- 未配置令牌时，写请求加 `X-Litlib: 1`。**这不是身份验证**。若这台机上的实例已启用 `LITLIB_TOKEN`，从本机安全配置读取，并在请求的 Authorization 头中使用 Bearer 令牌；Bearer 本身也满足写请求头检查。不要把令牌贴进聊天、源码或日志。
- 成功响应是 `{"results":[...]}`。逐条检查 `status`：`added` / `updated` 表示已写入，`unrecognized` / `not_found` / `error` 表示该条未成功。HTTP 200 可能含部分失败；用 `input`、`key`、`title` 及可能出现的 `note` 核对，不要只凭 HTTP 状态报告完成。
- `401` 优先检查鉴权；`403` 优先检查写请求头；`400` 检查参数及项目是否存在。超时后，先确认记录是否已写入再决定是否重试。重复添加已有条目会更新书目信息，不是只读查询。
- 新加的条目如果有 arXiv 号，且用户没有在文献页关掉「自动下载 PDF」，会在后台排队下载 PDF，结果里 `pdfQueued: true`；排队进度见 `GET /api/pdf-queue`。用户要求「不下载 PDF」时，添加前先说明这个设置，不要替用户改。
- 只在用户授权读取整个库时才用 `GET /api/all`（按集合返回记录，含 `rev`）；不要把原始结果当作可公开内容。日常心跳只用 `/api/rev`。

## 每日 arXiv：应用已打开

用户在文献页订阅后，本地服务每天从 arXiv 取所选分类的新论文，并在本机排序。agent 可以读取当天列表，帮用户写摘要或初筛；改动状态和收入文献库都属于写入，需要用户授权。

```sh
curl -fsS --max-time 10 "$BASE/api/feed"                      # 最新一天；?day=YYYY-MM-DD 指定日期；?state=later|accepted|dismissed
curl -fsS --max-time 35 "$BASE/api/feed/accept" -H 'Content-Type: application/json' -H 'X-Litlib: 1' \
  --data '{"id":"2612.04478","project":"my-project","tags":["领域/宇宙学"]}'
curl -fsS "$BASE/api/feed/state" -H 'Content-Type: application/json' -H 'X-Litlib: 1' --data '{"id":"2612.04478","state":"later"}'
```

- `GET /api/feed` 返回 `days`（每天的篇数）、`items` 和 `status`。每条有 `tier`（`lib` 库内论文更新、`must` 关注作者、`cite` 库内引用推荐、`rel` 相关、`rest` 其余）、`reasons`（推荐理由）、`extra.tags` / `extra.projects`（本机建议）以及可选的 `ai`。待处理列表每天最多 20 条 `cite`，按 `cites`（已识别的不同库内被引论文标识）的长度降序，同数按相关度分数排序。
- `state` 只能是 `later`、`dismissed` 或空字符串（移回待处理）。“不相关”会让以后相似的论文排得靠后。
- `accept` 先查 INSPIRE；INSPIRE 还没收录时用 arXiv 信息建临时条目（`status: provisional`），之后自动补全。新条目可能依据设置自动下载 arXiv PDF。
- 不要替用户修改订阅设置（`/api/feed/settings`）。`/api/ai/*` 只供应用自己的页面使用（需要应用启动时注入的口令，或 `LITLIB_TOKEN`）；不要读取或设置模型、key 和调用记录。

## App 内的科研 Agent

App 中的「文献库 Agent」是用户交互入口，不是给外部自动化的 API。不要模拟确认按钮或绕过批量预览。模型只返回结构化建议；App 验证数据并等待用户确认后写入。能由用户原句唯一确定的受支持单条指令可在本机直接写入，不经过模型。外部自动化继续使用上面列出的 HTTP 或下面的 CLI 接口。

## CLI：应用关闭时

以下命令使用应用默认的数据入口；如果已在应用中迁移数据目录，CLI 会沿该入口下的 `location.json` 解析。若应用装在 `/Applications` 或别处，请修改 `SERVER`；有源码时也可指向源码目录的 `server/server.py`。**不要省略 `LITLIB_DATA`**，否则 CLI 会使用脚本旁的 `data` 目录，不一定是应用的库。

```sh
SERVER="$HOME/Applications/文献库.app/Contents/Resources/server/server.py"
export LITLIB_DATA="$HOME/Library/Application Support/litlib"

/usr/bin/python3 "$SERVER" --projects --json
/usr/bin/python3 "$SERVER" --add 1602.03837 --json
# 指定已有项目时：
/usr/bin/python3 "$SERVER" --add 1602.03837 --project my-project --json
```

`--projects --json` 返回项目清单；`--add … --json` 返回逐条结果的数组（不是 HTTP 的 `results` 对象）。批量时只要有一项不是 `added` 或 `updated`，命令退出码为 `2`，成功的条目仍可能已经写入。

## Windows 便携版

Windows 同样监听 `http://127.0.0.1:8787`，上面的 HTTP 示例可用（PowerShell 请调用 `curl.exe`，也可用 `Invoke-RestMethod`）。关闭应用后，在解压目录使用包内 CLI；不要省略 `LITLIB_DATA`。

```powershell
$env:LITLIB_DATA = Join-Path $env:LOCALAPPDATA 'LitLib'
.\backend\litlib-server.exe --projects --json
```

## 给 AI 的示例任务

> 在这台 Mac 的 LitLib 中添加 arXiv:1602.03837，不指定项目。先检查本地服务是否在线，告知我自动下载 PDF 的行为，然后调用 `/api/add`，只报告实际返回的题名与写入结果。
