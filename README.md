# Ocean Becoming · V0.1

一个持续运行的数字个体实验。Ocean 可以自主决定是否记忆、探索、交流、更新认知或修订自我定义，也可以保持原样。工程验收关注连续性、权限和可追溯性，不判断是否产生意识。

![Observer 桌面观察窗口，使用测试数据](docs/observer.png)

图中是装入测试数据的观察窗口。新数据库只有初始人格 V1，记忆和 Wiki 为空。

## 本地启动

要求 Python 3.11 以上，推荐 Python 3.12 和 uv。首次安装依赖需要访问软件包源。

```bash
cd ocean_becoming
uv sync --locked
uv run python main.py
```

打开 [本机观察站](http://127.0.0.1:8765)。如果没有设置管理员口令，首次启动会创建 `data/admin.token`。在另一个终端从项目根目录读取它，粘贴到登录框即可。不要把口令发到聊天、日志或仓库。

```bash
cat data/admin.token
```

1. 点击 **启动运行**。未发消息也会开始激活。打开事件详情或点击轮次编号检查执行轨迹。
2. 进入 **交流记录** 查看 Ocean 主动发来的消息，也可以选择 Creator 发送消息。来信由下一轮读取。可在 **长期记忆 → 原始经历** 查看已经提交的记录。
3. 点击 **暂停** 等待本轮提交。选择 **运行控制** 可预览恢复影响。**停止** 会取消尚未提交的本轮。关闭浏览器不会停止进程。
4. 结束实验时先点击 **停止**，再在终端按 Ctrl+C 退出服务。若上次运行意图为 Running，再次启动服务时会自动继续。进程异常退出后需重启服务或由外部进程管理器重新拉起。

**默认是无付费调用的离线演示。** demo 只分段回放固定的状态文字，读信后不回复，不模拟思考或人格成长。本地 char-v1 是字符相似检索。要观察自主行为请接入真实模型，要进行语义检索请另行配置嵌入模型。

## 在观察站设置模型

管理员登录后打开 [模型设置](http://127.0.0.1:8765/#settings)。如果 Ocean 正在运行，先点击右上角的暂停，等待本轮结束。设置按分类单独保存。

1. 在 **推理模型** 选择 **OpenAI 兼容**。填写 Base URL、模型 ID、API Key，以及每百万 Token 的输入和输出单价。免费本地服务可填 0。高级参数里可以设置上下文窗口、最大输出、输出参数名和流式用量统计。
2. 点击 **测试连接**。测试使用当前表单，向目标服务发出一次固定请求，不附带个体历史，不执行工具，不保存修改。请求计入现有预算，可能产生费用。
3. 点击 **保存并应用**，检查右侧当前配置。无需重启。确认后点击启动或继续运行。历史、记忆和人格保留。
4. **嵌入模型** 和 **网络搜索** 可单独配置和测试。**资源预算** 可调整每日费用、请求上限、单轮超时、工具次数等。每次更换嵌入模型或服务地址后会按新配置建立独立索引，旧文本可能发送至新的嵌入服务。

页面设置保存在当前数据目录的 `services.local.json`，按已保存的分类覆盖 YAML。界面输入的密钥以明文存放在本地文件中，文件权限为 0600，不进入 Git 或 SQLite 备份，API 不回显密钥。原地址下密钥留空会保留现有密钥，更换地址需重新输入。切回离线模式时可以选择清除本地密钥。清除操作不改写 .env，而是停用该分类的密钥。

## 通过文件连接真实服务

如果希望完全恢复文件配置，先退出 Web 服务，将数据目录中的 `services.local.json` 移至安全备份位置再启动。此前的个体数据库保持不变。

```bash
cp -n config.yaml config.local.yaml
cp -n .env.example .env
```

编辑本机副本。配置优先级是 `OCEAN_CONFIG` 指定的文件、`config.local.yaml`、`config.yaml`。环境变量优先于 .env。手动编辑文件后需要重启服务。若要与演示完全隔离，先设置 `OCEAN_DATA=data/experiment-01`，该目录将产生独立口令和个体。只更换模型时保持数据目录不变。

| 配置 | 填写方式 |
|---|---|
| model | provider 改为 openai，base_url 指向兼容服务根路径，例如以 /v1 结尾。name 使用实际模型 ID，密钥填入 OCEAN_MODEL_KEY。必须支持 Chat Completions、流式输出与函数调用。 |
| model.context / output | 按服务的上下文窗口、输出上限填写。输出参数默认 max_tokens，如有需要可加入 output_field: max_completion_tokens。若不支持 stream_options，将 stream_usage 设为 false。 |
| embedding | provider 改为 openai，填写独立的 base_url、name、input_per_million 和 OCEAN_EMBEDDING_KEY。接口需支持批量 /embeddings。更换模型会建立独立索引。 |
| search | 百炼增强搜索见下文。其他服务选 tavily 或 generic，填写 url、per_request 和 OCEAN_SEARCH_KEY。发送 Bearer 认证的 JSON POST，请求包含 query 和 max_results，预期返回 results 数组。每项含 title、url、content 或 snippet。不会自动访问结果链接。 |
| limits | 默认单轮 90 秒、6 次工具、7 次模型请求、2 次故障重试。重试共用本轮额度。默认每分钟 30 次、每天 2,000 次服务调用，搜索每天 20 次且每轮最多一次，日费用上限 2 美元，数据库软上限 512 MiB。 |
| senders | 每个身份指定 name、type 和 token_env。后者是独立令牌的环境变量名。默认 human_001 映射 OCEAN_CREATOR_TOKEN。 |
| 访问与路径 | OCEAN_ADMIN_TOKEN 控制开发者权限。OCEAN_VIEWER_TOKEN 允许只读研究访问。各角色口令应随机、互不相同且至少 16 位。OCEAN_PORT 默认 8765。OCEAN_DATA 默认 data。 |

**先填写真实费率。** 推理输入、输出和嵌入输入单价按每百万 Token 的美元数填写。搜索按每次请求美元数填写。未填写的在线费率会阻止启动。确实免费的本地兼容服务可填写 0，回环地址允许 HTTP 和空密钥。远端仅允许 HTTPS，适配器在根路径后添加 /chat/completions 或 /embeddings。

费用按 UTC 自然日限制。发请求前按配置上界预留，已返回的用量按配置单价结算。缺少服务商用量或进程中断时保留估算或待核对金额。停止、重试和回退都不会撤销已经产生的外部调用。**本地限额依赖价格与服务返回值，请同时在服务商侧设置硬额度。**

### 百炼联网搜索增强版

在「模型设置 → 网络搜索」选择「百炼增强搜索」，填写每次搜索的美元预算单价，测试连接后保存。也可以在 YAML 的 search 下设置 `provider: bailian`、下方的 `url` 和 `per_request`。搜索按一次工具调用计入限额，单价用于本地估算，实际扣费和免费额度以百炼账单为准。

密钥优先读取 `DASHSCOPE_API_KEY`（须是百炼通用 `sk-` 或工作空间的 `sk-ws-` Key，`sk-sp-` 开头的 Token Plan 专属 Key 仅用于模型调用，调用此 MCP 会返回 401）。要复用百炼 CLI 已登录账户的普通 API Key，在 `~/.config/ocean-becoming/mcp.toml` 写入以下配置，按 `bl config show` 的 `config_file` 修改路径。该文件只引用密钥位置，切换或关闭搜索不修改百炼凭据。

```toml
[mcp_servers.EnhancedSearch]
type = "streamable-http"
url = "https://dashscope.aliyuncs.com/api/v1/mcps/EnhancedSearch/mcp"
bearer_token_env_var = "DASHSCOPE_API_KEY"
api_key_file = "~/.bailian/config.json"
```

Ocean 的 `web_search` 直接通过 MCP 调用 `search_pro`，仅向固定端点发送 Bearer 凭据和公开搜索词，无需启动 CLI。关键词至少 2 个字符，默认返回 3 条，最多 5 条。网页摘要和来源会进入本轮工具结果和原始经历。离线 demo 不会主动调用工具。

## 身份与交流

接入支持工具调用的模型后，即使没有任何历史来信，Ocean 也可以在任意一轮自主发起交流。每轮提供授权联系人 ID、名称、类型及当前分支最近至多三条发信摘录。收信和发信均不强制，未设置定时问候或发信目标。离线演示不主动发信。

- 主动发送时调用 `send_message`，传入 `recipient_id` 和 `content`。回复指定消息时额外传入 `reply_to`。
- 整轮提交成功后记录 `message.sent` 事件。「交流记录」会自动刷新，其他页面会出现新消息提示。浏览器只在本地保存该个体及角色上次查看的发信轮次。
- `GET /api/messages` 的 `kind` 区分来信（`incoming`）、关联回复（`reply`）、该轮未读到对方来信的主动发信（`proactive`），以及同轮有来信但未指定回复对象的独立消息（`standalone`）。

服务绑定 127.0.0.1。观察者能读取全部实验内容，请只把观察者口令交给获准研究的人。发送者令牌只能访问本人的身份及信箱。演示身份无需设置发送者令牌即可由管理员在页面中使用。独立 API 客户端需设置该令牌并重新启动服务。

```bash
# 在调用方环境中预先设置 OCEAN_CREATOR_TOKEN
curl -X POST http://127.0.0.1:8765/api/messages \
  -H "Authorization: Bearer $OCEAN_CREATOR_TOKEN" \
  -H "Idempotency-Key: experiment-001-message-01" \
  -H "Content-Type: application/json" \
  -d '{"sender_id":"human_001","content":"你最近在思考什么？"}'

curl http://127.0.0.1:8765/api/messages \
  -H "Authorization: Bearer $OCEAN_CREATOR_TOKEN"
```

新消息返回 201、message_id、received_at 和 pending。重试使用原请求键与原正文，内容变更会收到 409。相同发送者的下一条新消息请换键。服务器决定身份和时间。Ocean 的回复或主动联系提交到本地发件箱，由授权对象通过 API 读取。没有第三方消息推送。

## 运行与恢复

- **仅恢复人格**会生成内容相同的新版本，保留活动路径、Wiki、记忆与上轮摘要。
- **完整状态回退**会以指定检查点作为认知父节点，恢复当时可见的记忆、Wiki、自我定义及上下文。此后旧路径对模型不可见，研究者仍能查看归档。运行时只有一个活动个体。
- 两者均要求当前为暂停或停止状态。输入原因、预览、确认后，手动恢复运行。真实时间、费用、已发回复、已处理标记和待处理收件箱均保留。
- **异常恢复**依据最近一次原子提交。未提交的状态变更丢弃，尝试的原始事件和不确定费用保留。重新运行可能再次请求模型，但不会重发已提交的本地消息。

## 备份与索引维护

先停下循环并退出 Web 服务。以下命令与运行服务互斥。备份输出使用新文件名。

```bash
uv run python -m ocean.maintenance verify
uv run python -m ocean.maintenance backup --output data/backup-01.db
uv run python -m ocean.maintenance reindex
uv run python -m ocean.maintenance reindex --reset
```

普通 reindex 补齐当前路径缺失的向量。--reset 清除当前嵌入模型的派生向量后重新计算。远端嵌入会发送原始文本并可能计费。运行时每轮也会补齐一批。原始记忆与版本记录保持不变。

灾难恢复时先保留原数据目录，在全新的数据目录中将一致性备份复制为 state.db，设置 OCEAN_DATA 指向该目录并运行 verify。不要把旧 WAL 混入新目录。备份可能包含 Running 意图，也可能早于后续实际账单与发信记录。启动前核对外部状态，日常回退请使用控制台。

## 测试与排障

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run pytest -s tests/test_endurance.py
```

- 登录失败时核对当前数据目录与 OCEAN_ADMIN_TOKEN。服务重启会使旧会话失效。
- 模型报错时核对地址后缀、模型名称、工具调用能力、输出参数、费率和上下文大小。上下文按 UTF-8 字节保守估算，不会静默截断运行规则。
- 限额用完时进入 Paused。检查实际调用明细和预留金额后再恢复。异常进入 Error 时，修正配置或存储问题后点启动。
- 发现第二个实例占用锁时，使用原进程。不要启动多个 worker 或开启热重载。数据库软上限按轮检查，持续运行前应安排备份和磁盘监控。
- 数据库保存消息、模型公开输出、工具结果及审计数据，默认不加密。远端模型可见当轮上下文，嵌入服务可见待索引文本和查询，搜索服务可见关键词。请只使用允许传给这些服务的实验材料。

更多细节见 [运行设计与接口](docs/implementation.md) 和 [验证记录](docs/verification.md)。
