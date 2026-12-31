# Ocean Becoming V0.1 运行设计

## 一轮的边界

```mermaid
flowchart LR
    A[检查预算和运行意图] --> B[冻结检查点、时间、收件箱]
    B --> C[选择上下文和记忆]
    C --> D[流式模型]
    D -->|可选| E[校验与调用工具]
    E -->|返回数据| D
    D -->|结束或不行动| F[原子提交]
    F -->|继续运行| A
    D --> G[事件与费用账本]
    E --> G
    F --> G
    G --> H[Observer / SSE]
```

- `main.py` 默认只监听回环地址。FastAPI 生命周期持有数据目录的进程锁，同一事件循环内仅运行一个 Runtime 任务。
- `ocean/runtime.py` 给每次激活分配单调递增的 Cycle ID。按首次启动时间、UTC 时间、主机时区、累计运行时长与上轮间隔构造输入，时长使用单调时钟。运行时长以轮次为单位持久化，异常中断可能少计最后一轮。
- `ocean/prompts.py` 的 RUNTIME 是唯一高权限模型指令。初始 SELF 只用于创世记录。后续自我定义作为低优先级数据块传入，工具注册、收件人、额度和运行开关始终由 Python 控制。
- `ocean/services.py` 按调用号拼接流式工具参数，收到完整结束信号才可执行。公开文本、服务返回的 reasoning_summary 和工具记录可见。没有公开摘要时不生成替代推理记录。非流式服务和其他协议需新增对应适配。
- `ocean/tools.py` 和 `ocean/results.py` 验证输入与成功返回。消息、网页、Wiki 和历史都是不可信数据。高权限工具白名单独立于文本判断。语义层面的诱导和错误结论仍可能发生，实验时应复核证据。
- `ocean/store.py` 将人格版本、Wiki 版本、长期记忆、回复、消息确认、轮次成功事件与检查点在一个 SQLite 事务内提交。模型和网络等待不会持有写事务。已发网络请求的账本与原始事件独立提交。外部故障只对短暂错误做有限退避。
- `ocean/memory.py` 使用独立向量表，原始观察和主动长期记忆分开。最近三条有效长期记忆可自动进入上下文，模型还能按语义与时间主动检索。列表检索先应用可见性与属性过滤，再比较余弦相似度。纠正通过 corrects 关联原文，模型查询跳过被更正项，研究者保留原文。
- `ocean/api.py` 面向开发者、观察者和发信者提供授权接口。`observer/` 使用原生浏览器模块，无前端构建步骤，Markdown 禁用原始 HTML、外链与图片加载，仅在文本中解析内部 Wiki 链接。

## 数据与版本

数据库定义见 [schema.sql](../ocean/schema.sql)。初始版本号为 1，运行中保留 WAL 和外键约束。SQLite 为权威数据源，Wiki 与人格以 Markdown 全文保存。

| 记录 | 作用 |
|---|---|
| runtime、cycles、heads、visible | 个体 ID、控制意图、每次激活、检查点父指针和可见路径 |
| events | 追加式审计、原始输入、模型输出、工具详情和异常。触发器阻止常规更新与删除 |
| memories、vectors、recalls | 记忆原文、可重建向量和召回轨迹 |
| wiki、prompts | 页面版本、别名与链接、人格历史、来源及修改原因 |
| inbox、outbox | 发送者与幂等键去重、处理轮次和实际发出的本地回复 |
| usage、restores | 费用预留与结算、恢复幂等记录和来源 |

完整回退新建检查点并指向目标历史节点。可见集合只包含该节点的祖先和新节点。人格回退沿用原活动路径。两者均复制历史正文到新版本并留下开发者操作记录。旧路径可供审计，不能通过模型工具检索。预览包含新旧路径差异和待处理消息数，确认时校验当前检查点与请求内容。

## HTTP 接口

默认地址为 http://127.0.0.1:8765。程序客户端使用 Authorization Bearer 凭据，浏览器使用同源 HttpOnly 会话，写入请求需带 X-Ocean 头。所有接口均以 /api 开头。

| 方法与路径 | 参数和结果 |
|---|---|
| GET /settings | 仅开发者可读取当前服务配置、密钥是否存在和设置版本 revision |
| POST /settings/test | 对指定分类发一条固定测试请求，不启动轮次。按当前预算与表单费率记账 |
| POST /settings | 提交 section、revision、values 和可选 api_key 或 clear_key。仅在无活跃循环时应用，设置版本冲突返回 409 |
| GET /runtime | 状态、运行意图、阶段、时间、当前模型、版本、预算和统计 |
| POST /runtime/{action} | start、pause、resume、stop。暂停等待本轮结束，停止撤销未提交修改 |
| GET /events | SSE。使用 Last-Event-ID 或 after 从持久化序号继续 |
| GET /history、GET /cycles/{id} | 历史倒序分页入口 before，或按轮次查看事件和费用。轮次事件以 after 续读，每页至多 200 条 |
| GET /usage | 最近 100 条调用。可传 before 时间继续查看 |
| GET /tools | 九个工具的输入和成功结果 JSON Schema。工具不可通过 HTTP 直接调用 |
| GET /identities、GET 或 POST /messages | 授权身份、分页消息及发送。POST 必须提供 Idempotency-Key |
| GET /memories | query、from、to、type、source、scope、limit、cursor、archive。scope 可为 selected 或 raw。在线查询向量需管理员权限 |
| GET /memories/{id}、GET /memories/{id}/recalls | 审计原文和检索历史 |
| GET /wiki、GET /wiki/{id} | query 搜索，revision 选择历史版本，archive 允许查看归档 |
| GET /wiki/{id}/versions、GET /wiki/{id}/diff | 版本列表及 a、b 两个 revision 的正文差异 |
| GET /identity、GET /identity/versions、GET /identity/diff | 当前人格、全部版本及 a、b 两版差异 |
| GET /checkpoints | 最新 100 个检查点，before 为上页末项 ID |
| POST /restores/preview、POST /restores | 两次请求正文须相同。确认时附带 X-Preview 和 Idempotency-Key |

仅恢复人格的请求示例为 `{"mode":"prompt_only","expected_head":30,"prompt_version":5,"reason":"复核历史认知"}`。完整回退将 mode 改为 full，使用 checkpoint_id 替换 prompt_version。检查点已变更时返回 409，需重新预览。

## 观察与运行限制

首次只激活离线 demo。真实配置需要匹配对应模型协议，不包含训练、Shell、通用文件操作、自我复制、外部支付或工具动态注册。模型提出写操作后，界面中 staged 只表示本轮暂存，最终结果以 cycle.committed 或 cycle.aborted 为准。

当前向量检索是单机线性扫描，适合初期小规模实验。SQLite 本地写操作和部分检索在主事件循环中完成，大数据集应先测延迟。累计成本是本地估算，无法保证外部供应商只计费一次。对实验结果做研究时，应同时保留配置版本、模型标识和原始记录。
