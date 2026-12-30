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
2. 进入 **交流记录**，选择 Creator 发送消息。新消息由下一轮读取。可在 **长期记忆 → 原始经历** 查看已经提交的记录。
3. 点击 **暂停** 等待本轮提交。选择 **运行控制** 可预览恢复影响。**停止** 会取消尚未提交的本轮。关闭浏览器不会停止进程。
4. 结束实验时先点击 **停止**，再在终端按 Ctrl+C 退出服务。若上次运行意图为 Running，再次启动服务时会自动继续。进程异常退出后需重启服务或由外部进程管理器重新拉起。

**默认是无付费调用的离线演示。** demo 只分段回放固定的状态文字，读信后不回复，不模拟思考或人格成长。本地 char-v1 是字符相似检索。要观察自主行为请接入真实模型，要进行语义检索请另行配置嵌入模型。

## 连接真实服务

```bash
cp -n config.yaml config.local.yaml
cp -n .env.example .env
```

编辑本机副本。配置优先级是 `OCEAN_CONFIG` 指定的文件、`config.local.yaml`、`config.yaml`。环境变量优先于 .env。配置变更需要重启服务。若要与演示完全隔离，先设置 `OCEAN_DATA=data/experiment-01`，该目录将产生独立口令和个体。只更换模型时保持数据目录不变。

| 配置 | 填写方式 |
|---|---|
| model | provider 改为 openai，base_url 指向兼容服务根路径，例如以 /v1 结尾。name 使用实际模型 ID，密钥填入 OCEAN_MODEL_KEY。必须支持 Chat Completions、流式输出与函数调用。 |
| model.context / output | 按服务的上下文窗口、输出上限填写。输出参数默认 max_tokens，如有需要可加入 output_field: max_completion_tokens。若不支持 stream_options，将 stream_usage 设为 false。 |
| embedding | provider 改为 openai，填写独立的 base_url、name、input_per_million 和 OCEAN_EMBEDDING_KEY。接口需支持批量 /embeddings。更换模型会建立独立索引。 |
| search | provider 选 tavily 或 generic，填写 url、per_request 和 OCEAN_SEARCH_KEY。发送 Bearer 认证的 JSON POST，请求包含 query 和 max_results，预期返回 results 数组。每项含 title、url、content 或 snippet。不会自动访问结果链接。 |
| limits | 默认单轮 90 秒、6 次工具、7 次模型请求、2 次故障重试。重试共用本轮额度。默认每分钟 30 次、每天 2,000 次服务调用，搜索每天 20 次且每轮最多一次，日费用上限 2 美元，数据库软上限 512 MiB。 |
| senders | 每个身份指定 name、type 和 token_env。后者是独立令牌的环境变量名。默认 human_001 映射 OCEAN_CREATOR_TOKEN。 |
| 访问与路径 | OCEAN_ADMIN_TOKEN 控制开发者权限。OCEAN_VIEWER_TOKEN 允许只读研究访问。各角色口令应随机、互不相同且至少 16 位。OCEAN_PORT 默认 8765。OCEAN_DATA 默认 data。 |

**先填写真实费率。** 推理输入、输出和嵌入输入单价按每百万 Token 的美元数填写。搜索按每次请求美元数填写。未填写的在线费率会阻止启动。确实免费的本地兼容服务可填写 0，回环地址允许 HTTP 和空密钥。远端仅允许 HTTPS，适配器在根路径后添加 /chat/completions 或 /embeddings。

费用按 UTC 自然日限制。发请求前按配置上界预留，已返回的用量按配置单价结算。缺少服务商用量或进程中断时保留估算或待核对金额。停止、重试和回退都不会撤销已经产生的外部调用。**本地限额依赖价格与服务返回值，请同时在服务商侧设置硬额度。**

## 身份与交流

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
