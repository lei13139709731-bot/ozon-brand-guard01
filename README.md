# ozon-brand-guard

Ozon 跟卖监控与品牌保护系统。项目以“只读监控、证据优先、人工审批、默认
dry-run”为边界，帮助卖家管理自有商品、导入有来源的卖家快照、识别风险、保存
证据并保护自有商品的最低售价。

> 当前进度：第一至第十阶段代码已实现。项目包含本地导入、检测、相似度、不可变证据、
> 报告、人工审批、批准材料包、最低售价、dry-run 调价、中文管理后台，以及
> Docker/PostgreSQL/Windows 部署、备份恢复、三层健康检查和最终验收脚本。所有真实
> Ozon endpoint 仍未完成官方核验，真实网络、真实调价、远程图片下载和自动提交默认
> 关闭。本机没有 Docker/PostgreSQL 时，最终状态必须标记为“代码完成，Docker/
> PostgreSQL 实机验收待执行”，不能冒充完全生产验收通过。

本项目不提供自动踢除卖家、自动恶意投诉、绕过平台权限或攻击竞争对手的能力。
系统只提供数据监控、风险分析、证据整理、人工审批、申诉草稿和对自有商品的价格
保护功能。任何申诉材料都必须由人工审核，并由人工通过 Ozon 官方渠道提交。

## 功能和阶段

完整实施计划使用严格的测试门禁：

1. **项目骨架（已完成）**：配置、脱敏日志、异步数据库、基础模型、Alembic、
   `/health`、调度器生命周期、Docker、Ruff、MyPy、Pytest。
2. **商品和快照导入（已完成）**：商品 CRUD，CSV/JSON 快照导入，来源与原始数据保留，
   CSV 公式注入防护，事务和错误行报告。
3. **检测和风险评分（已完成）**：新卖家、卖家数变化、异常低价、白名单、事件去重和可解释
   风险评分。低价本身不能产生 critical 风险。
4. **图片和文本相似度（已完成）**：pHash/dHash/aHash、多语言文本归一化、安全图片
   下载、DNS/重定向/对端 IP SSRF 防护、大小/像素/MIME 限制和私有内容哈希缓存。
5. **证据和报告（已完成）**：不可覆盖的证据文件、SHA-256、受限对比图、HTML
   报告、可选 PDF 和仅供人工复核的中性申诉草稿；不包含审批或自动提交。
6. **人工审批（已完成）**：investigate/approve/reject/ignore/resolve/reopen 状态机、
   管理员保护、乐观并发、幂等、不可变审批历史和批准后的本地材料包。
7. **Ozon 客户端（已完成）**：连接池、有限超时、有限重试、429/5xx 处理、
   响应大小/深度限制、只读保护、MockTransport 合约验证和同步运行历史；
   未核对的端点始终 fail-closed。
8. **自有商品调价（已完成）**：模拟、最低价保护、幅度/频次/冷却限制、熔断、
   并发锁和双开关保护。没有真实价格更新实现。
9. **管理后台（已完成）**：中文仪表盘、商品、导入、事件、审批、证据、成本、
   dry-run 规则、Ozon Mock 状态和审计日志。
10. **部署与最终验收（代码完成）**：非 root 多阶段镜像、强化 Compose、
    PostgreSQL 专项测试、Windows 脚本、备份恢复、健康检查、安全扫描和中文文档。

每个阶段都必须依次通过 `ruff check .`、`mypy app` 和 `pytest`，前一阶段未通过时
不得开始下一阶段。

## 架构

```mermaid
flowchart LR
    A["FastAPI / 管理后台"] --> B["应用服务层"]
    C["APScheduler"] --> B
    D["手工或授权数据源"] --> B
    B --> E["SQLAlchemy 仓储"]
    E --> F["SQLite / PostgreSQL"]
    B --> G["证据与报告存储"]
    B -. "仅已核对端点、显式 live mode" .-> H["Ozon Seller API"]
    B --> I["脱敏结构化日志与审计日志"]
```

服务端环境变量是唯一的 live-mode 控制面。管理页面和普通 API 不能切换
`OZON_LIVE_MODE`。

## 最终目标目录

以下是当前完整结构的主要部分：

```text
ozon-brand-guard/
├── app/
│   ├── api/                    # health、products、imports、incidents 等路由
│   ├── clients/                # 第七阶段：Ozon/Mock 客户端与端点清单
│   ├── database/               # 异步引擎、会话和基础类
│   ├── models/                 # 基础数据模型和不可变审批历史
│   ├── providers/              # 第二阶段：手工/授权快照 Provider
│   ├── repositories/           # 第二阶段起：数据访问边界
│   ├── schemas/                # Pydantic API 契约
│   ├── services/               # 检测、证据、审批、调价等业务服务
│   ├── static/                 # 第九阶段：后台静态资源
│   ├── templates/              # 第五/九阶段：报告和后台模板
│   ├── utils/                  # 安全下载、哈希、金额、时间工具
│   ├── workers/                # 调度器和有界任务
│   ├── config.py
│   ├── constants.py
│   ├── dependencies.py
│   ├── logging_config.py
│   └── main.py
├── alembic/                    # 版本化数据库迁移
├── examples/                   # 第二阶段：安全示例 CSV/JSON
├── docs/                       # 第十阶段：部署、安全、备份和最终验收文档
├── scripts/                    # PowerShell 与 POSIX 启动/测试脚本
├── storage/
│   ├── evidence/
│   ├── reports/
│   └── uploads/
├── tests/
│   ├── fixtures/
│   ├── integration/
│   └── unit/
├── .env.example
├── .env.production.example
├── .dockerignore
├── .gitignore
├── AGENTS.md
├── alembic.ini
├── compose.yml
├── Dockerfile
├── Makefile
├── pyproject.toml
├── requirements.lock
├── requirements-security.lock
└── README.md
```

## 主要数据模型

| 模型 | 用途与关键约束 |
|---|---|
| `products` | 自有商品；`offer_id` 唯一；SKU 有索引；所有金额为 `Numeric/Decimal`；最低价非负 |
| `sellers` | 外部卖家身份及首次/最近发现时间；外部 ID 唯一 |
| `seller_snapshots` | 带导入批次、来源、采集时间和原始 JSON 的不可变快照；商品/卖家/时间复合索引 |
| `authorized_sellers` | 按品牌和有效期管理的授权卖家记录 |
| `similarity_results` | 图片/标题/描述/品牌相似度；Numeric 分数、阈值、算法版本、哈希、结构化错误及快照级幂等约束 |
| `incidents` | 待人工复核的风险事件；分数限制 0–100；保存可解释因子、唯一去重键、出现次数、审批版本号和各状态时间；默认 `pending_review` |
| `incident_reviews` | 不可变人工状态历史；保存动作、前后状态、认证主体、理由、备注、安全决策摘要、请求 ID 和幂等键 |
| `evidence` | 关联事件、快照和相似度结果的不可覆盖证据；保存安全产物键、受控相对路径、SHA-256、MIME、字节数、采集时间和结构化元数据 |
| `price_rules` | 最低价、幅度、频次、冷却和策略；默认禁用且 dry-run |
| `price_changes` | 调价提议、模拟和实际结果的不可变历史 |
| `notification_logs` | 通知渠道、收件人、状态和失败信息 |
| `audit_logs` | 重要操作的前后值、操作者、请求 ID 和来源 IP |
| `system_settings` | 非密钥业务配置；Ozon API Key 禁止存入该表 |
| `ozon_sync_runs` | 不含凭据的 Mock/只读同步摘要；保存端点版本、核验状态、计数、有限错误、检查点、请求指纹、幂等键和活动锁 |

数据库约束是业务校验之外的第二道防线。后续服务层仍需显式校验权限、状态机和并发
条件。

## 安全边界

- 默认 `OZON_LIVE_MODE=false`、`REPRICING_DRY_RUN=true`、
  `OZON_ALLOW_REAL_NETWORK=false`、`OZON_READ_ONLY_MODE=true`，价格规则
  `enabled=false`/`dry_run=true`。
- 第七阶段的同步验证只接受注入的进程内 MockTransport 和 `/mock/` 路径，不需要
  Ozon 凭据。所有真实 Ozon 端点仍未官方核验，客户端在任何 HTTP 请求前 fail-closed。
  当前没有网页抓取、真实调价或投诉提交代码。远程图片服务只处理导入快照明确提供的
  URL，且默认关闭。
- 真实调价未来必须同时满足服务器 live mode、规则非 dry-run、最低价、单次幅度、
  每日次数、冷却、熔断、行级并发锁和审计要求。
- 所有密钥只从环境读取，不进入 API、页面、数据库或日志。日志对 API Key、
  Authorization、Client-Id、Token、Cookie、Session、Password 和 Secret 递归脱敏。
- 生产环境拒绝 debug、默认/短 `SECRET_KEY` 和 SQLite；live mode 缺少 Ozon
  凭据时拒绝启动。
- 外部 HTTP 请求必须设置有限超时和有限重试；401/403 等客户端错误不盲目重试。
- 未经授权的页面抓取、验证码绕过、反爬绕过和私有接口调用禁止实现。
- 远程图片下载在请求前验证全部 DNS 地址，并在连接后核对真实对端地址；每次重定向
  重新验证，拒绝 loopback、私网、link-local、保留、多播和 metadata 地址，同时限制
  协议、端口、重定向、连接/读取时间、字节数、像素数、MIME 和实际图像格式。
- 上传使用允许列表、随机文件名、MIME/内容校验和规范化目录边界；永不执行上传内容。
- 数据访问只用 ORM/参数化查询；金额不用 `float`；时间统一为 UTC-aware。
- 证据按 UUID 与 SHA-256 片段组成的唯一名称原子保存；正式证据不覆盖、不由临时文件
  清理自动删除。API 和报告均不暴露绝对路径。
- HTML 模板限定在应用模板目录并启用自动转义；原始 payload 默认不进入报告。PDF
  依赖缺失或导出失败时保留 HTML，并记录结构化错误和审计日志，不伪造 PDF 证据。
- 第五阶段草稿始终标记为内部初步草稿；第六阶段批准材料包只有 `approved` 事件才能
  生成，并引用人工审批记录和证据哈希。两者均不提供提交、投诉、外部传输或平台调用。
- 审批写接口只接受请求头中的管理员令牌，使用常量时间比较；缺少令牌返回 401，错误
  令牌返回 403。请求体不能指定或覆盖审批 actor，令牌不会进入响应、历史或日志。
- 事件状态只能由 `ApprovalService` 通过允许列表和条件更新改变；版本或状态不匹配会
  fail-closed。每次成功决定写入不可变 `incident_reviews` 和通用审计日志。
- 高风险动作需要显式人工权限和审计日志。管理后台身份认证、CSRF 和角色模型必须在
  可写后台功能启用前完成。

## Ozon API 待官方核对清单

项目不猜测 API 路径。以下能力需要在未来能够读取并人工复核当时的 Ozon Seller API
官方文档后，逐项核对请求方法、路径、请求体、分页、限流和响应字段：

| 能力 | 代码中的占位符 |
|---|---|
| 自有商品列表 | `TODO_VERIFY_WITH_OFFICIAL_DOCS: PRODUCT_LIST` |
| 单个/批量商品详情 | `TODO_VERIFY_WITH_OFFICIAL_DOCS: PRODUCT_INFO` |
| 自有商品价格读取 | `TODO_VERIFY_WITH_OFFICIAL_DOCS: PRICE_LIST` |
| 自有商品库存读取 | `TODO_VERIFY_WITH_OFFICIAL_DOCS: STOCK_LIST` |

当前注册表中上述四项的 `officially_verified` 均为 `false`。端点未核对时，客户端
必须抛出明确异常；live mode 下也不能调用占位路径。第一版不会实现竞争卖家页面抓取，
也没有价格、库存或商品修改接口。

## 环境要求

- Python 3.12
- 本地快速开发可用 SQLite
- 生产或 Docker 使用 PostgreSQL
- 可选：Docker Engine 和 Docker Compose v2

不要提交 `.env`。仓库只包含不具备真实凭据的 `.env.example`；任何真实密钥都应由
部署平台的 secret 管理功能提供。

## 本地安装

POSIX：

```bash
cp .env.example .env
make install
make migrate
make dev
```

Windows PowerShell：

```powershell
Copy-Item .env.example .env
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --reload
```

打开 `http://127.0.0.1:8000/health` 或交互文档
`http://127.0.0.1:8000/docs`。

## Docker 安装

```bash
cp .env.production.example .env.production
# 填写空白敏感项；不要改变文件中的只读、网络、live-mode 和 dry-run 安全值。
docker compose --env-file .env.production config
docker compose --env-file .env.production build --pull
docker compose --env-file .env.production up -d
```

`postgres` 必须先通过健康检查，`app` 才会启动。应用容器以非 root 用户、只读根文件
系统和最小 capability 运行；入口脚本有限等待数据库，并在 PostgreSQL advisory lock
内执行 `alembic upgrade head`。storage 和数据库都使用命名卷。PostgreSQL 不发布
宿主端口，应用默认只绑定 `127.0.0.1`。完整说明见
[`docs/DEPLOYMENT_DOCKER.md`](docs/DEPLOYMENT_DOCKER.md)。

## 环境变量

完整列表和安全默认值见 `.env.example`。关键变量：

- `APP_ENV`：`development`、`testing` 或 `production`。
- `LOG_LEVEL`：生产默认 `INFO`，生产禁止 `DEBUG`。
- `SECRET_KEY`：生产环境至少 32 字符且不能为示例值。
- `ADMIN_API_TOKEN`：写接口的独立预共享令牌；生产环境至少 24 字符且必须配置。
- `DATABASE_URL`：SQLAlchemy 异步 URL；生产必须使用 PostgreSQL。
- `HEALTH_CHECK_TIMEOUT_SECONDS`：readiness 数据库检查的有限超时。
- `FORWARDED_ALLOW_IPS`：可信代理地址允许列表；生产禁止 `*`。
- `OZON_CLIENT_ID` / `OZON_API_KEY`：仅在未来明确启用 live mode 时需要。
- `OZON_ALLOW_REAL_NETWORK`：真实 Ozon 网络总开关，默认 false。
- `OZON_READ_ONLY_MODE`：Ozon 客户端只读门禁，默认 true。
- `OZON_LIVE_MODE`：服务器级外部写操作总开关，默认 false。
- `REPRICING_DRY_RUN`：进程级调价模拟开关，默认 true。
- `HTTP_TIMEOUT_SECONDS` / `HTTP_MAX_RETRIES`：未来外部请求的有限预算。
- `*_STORAGE_PATH`：证据、报告和临时上传的受控根目录。
- `MAX_UPLOAD_BYTES` / `MAX_JSON_BODY_BYTES`：CSV 文件和 JSON 请求体硬限制，
  默认均为 5 MiB。
- `CREATE_INCIDENTS_ON_INITIAL_BASELINE`：首批快照是否创建事件，默认 false。
- `INCIDENT_DEDUP_WINDOW_HOURS`：活动事件去重窗口，默认 24 小时。
- `LOW_PRICE_PERCENT_THRESHOLD` / `LOW_PRICE_ABSOLUTE_THRESHOLD`：同币种低价阈值。
- `LOW_PRICE_MIN_SAMPLE_SIZE`：批次或授权卖家中位数所需最小样本量。
- `OWN_SELLER_EXTERNAL_IDS`：逗号分隔的自有卖家稳定 ID；用于排除自有身份。
- `IMAGE_COMPARISON_ENABLED` / `TEXT_COMPARISON_ENABLED`：本地相似度计算开关，
  默认均为 true。
- `IMAGE_*_THRESHOLD` / `*_SIMILARITY_THRESHOLD`：图片和文本算法的 Decimal 阈值。
- `REMOTE_IMAGE_DOWNLOAD_ENABLED`：远程图片下载总开关，默认 false。
- `REMOTE_IMAGE_*`：协议/端口允许列表、下载字节/像素上限、有限超时与重定向上限。
- `IMAGE_CACHE_PATH` / `IMAGE_CACHE_TTL_HOURS`：非公开、原子写入的图片缓存目录和 TTL。
- `SIMILARITY_ALGORITHM_VERSION` / `SIMILARITY_TASK_MAX_CONCURRENCY`：结果版本和任务/
  下载并发上限。
- `REPORT_ENABLE_PDF`：尝试生成可选 PDF；导出不可用时 HTML 仍成功，默认 true。
- `REPORT_MAX_INLINE_TEXT_LENGTH` / `REPORT_INCLUDE_RAW_PAYLOAD`：报告文本上限和原始
  payload 开关；后者默认 false。
- `REPORT_DEFAULT_TEMPLATE`：模板目录内的安全文件名，默认 `evidence_report.html`。
- `EVIDENCE_IMAGE_MAX_WIDTH` / `EVIDENCE_IMAGE_MAX_HEIGHT`：对比图最大尺寸。
- `EVIDENCE_COMPARISON_JPEG_QUALITY`：对比图 JPEG 质量。
- `EVIDENCE_CLEANUP_TEMP_FILES`：失败或完成后清理未登记的临时文件，默认 true。
- `APPROVAL_ENABLED` / `APPROVAL_REQUIRE_ADMIN` / `APPROVAL_REQUIRE_ACTOR`：审批总开关、
  管理员认证和认证主体要求，默认均为 true。
- `APPROVAL_REQUIRE_NOTES` / `APPROVAL_MIN_NOTES_LENGTH`：人工备注及最小长度，默认
  true / 10。
- `APPROVAL_REQUIRE_EVIDENCE` / `APPROVAL_MIN_EVIDENCE_ITEMS` /
  `APPROVAL_REQUIRE_HTML_REPORT` / `APPROVAL_REQUIRE_RISK_FACTORS`：批准前置证据门禁。
- `APPROVAL_ALLOW_CRITICAL_WITHOUT_EXTRA_CONFIRMATION`：critical 是否可免二次确认，
  默认 false。
- `APPROVAL_IDEMPOTENCY_REQUIRED` / `APPROVAL_REOPEN_CLOSED_INCIDENTS`：审批幂等和
  关闭事件重新打开开关，默认 true。
- `APPEAL_PACKAGE_*`：批准状态、HTML、可选 PDF 和证据 manifest 的材料包要求；材料
  只在本地生成，永不自动发送。

通知凭据也是环境变量；不得写入 `system_settings`。

## 数据库迁移

```bash
make migrate
make migration MSG="describe_change"
```

Windows：

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\alembic.exe revision --autogenerate -m "describe_change"
```

任何自动生成的迁移都必须人工检查 upgrade/downgrade、约束、索引和数据损失风险。
生产迁移前先备份并在副本演练。

## API 示例

当前接口：

- `GET /health`
- `GET /health/live`
- `GET /health/ready`
- `GET /api/products`
- `GET /api/products/{product_id}`
- `POST /api/products`
- `PATCH /api/products/{product_id}`
- `DELETE /api/products/{product_id}`：审计化软归档，不物理删除商品或历史记录
- `POST /api/products/import`
- `POST /api/imports/seller-snapshots/csv`
- `POST /api/imports/seller-snapshots/json`
- `GET /api/products/{product_id}/snapshots`
- `POST /api/products/{product_id}/detect`
- `GET /api/incidents`
- `GET /api/incidents/{incident_id}`
- `POST /api/monitor/run`
- `GET /api/monitor/status`
- `POST /api/similarity/snapshots/{snapshot_id}/compare?force=false`
- `GET /api/similarity/snapshots/{snapshot_id}`
- `POST /api/similarity/products/{product_id}/compare?force=false`
- `GET /api/similarity/products/{product_id}`：支持 `offset`、`limit` 和
  `comparison_type` 筛选
- `GET /api/incidents/{incident_id}/evidence`
- `POST /api/incidents/{incident_id}/collect-evidence?force=false`
- `POST /api/incidents/{incident_id}/generate-report`：请求体可选择 `include_pdf` 和
  `force`
- `GET /api/incidents/{incident_id}/report`
- `POST /api/incidents/{incident_id}/generate-appeal-draft?force=false`
- `GET /api/incidents/{incident_id}/appeal-draft`
- `POST /api/incidents/{incident_id}/investigate`
- `POST /api/incidents/{incident_id}/approve`
- `POST /api/incidents/{incident_id}/reject`
- `POST /api/incidents/{incident_id}/ignore`
- `POST /api/incidents/{incident_id}/resolve`
- `POST /api/incidents/{incident_id}/reopen`
- `GET /api/incidents/{incident_id}/reviews`
- `POST /api/incidents/{incident_id}/generate-approved-appeal-package`
- `GET /api/incidents/{incident_id}/approved-appeal-package`

所有 POST、PATCH、DELETE 写请求在配置 `ADMIN_API_TOKEN` 后必须携带
`X-Admin-Token`。未配置令牌时仅允许 development/testing 环境的 loopback 请求；
生产环境缺少令牌会拒绝启动。该令牌不会进入响应或日志。后续管理后台仍需升级为正式
身份认证和角色权限模型。审批接口比普通开发写接口更严格：即使在 development/testing，
默认也必须配置并提交管理员令牌，且 actor 固定来自认证上下文。

创建商品：

```bash
curl -X POST http://127.0.0.1:8000/api/products \
  -H "Content-Type: application/json" \
  -d '{"offer_id":"offer-1","sku":"sku-1","name":"Owned product","current_price":"100.00","minimum_price":"80.00"}'
```

健康检查响应：

```json
{
  "status": "healthy",
  "application": "ozon-brand-guard",
  "environment": "development",
  "database": "healthy",
  "migration": "current",
  "scheduler": "running",
  "admin_ui": "enabled",
  "ozon_api_enabled": false,
  "ozon_read_only": true,
  "real_network_allowed": false,
  "repricing_dry_run": true,
  "live_mode": false,
  "storage_status": "writable"
}
```

响应不会包含 API Key 或任何凭据。常规检测写接口只消费数据库中的快照和已保存的
相似度结果，不会隐式计算或下载图片。手动相似度接口仅在服务器显式设置
`REMOTE_IMAGE_DOWNLOAD_ENABLED=true` 时才会安全下载快照明确引用的图片；所有接口
都不会连接 Ozon、抓取页面、调整价格或提交投诉。报告、证据和申诉草稿响应不包含服务
器文件路径。审批和材料包接口也不会连接 Ozon、提交申诉或改变价格；价格规则和调价
API 仍属于后续阶段。

## 本地检测规则

- 每次快照导入使用持久化 `import_batch_id` 划分批次；首批默认只建立基线。
- 新卖家、卖家数增加、异常低价和未在品牌白名单中的身份形成中性风险信号，结论必须
  人工核验。卖家数减少只写审计记录。
- 授权卖家按稳定卖家 ID、品牌、启用状态和有效期判断；过期或其他品牌的授权不生效。
- 低价比较只使用同币种 `Decimal`：自有当前价、最低价、历史价、授权卖家中位数和
  当前批次中位数。缺失、零、负数或异常大的价格会被跳过，不进行汇率换算。
- 事件去重依赖数据库唯一键和事务。在窗口内重复检测更新最后发现时间、出现次数和
  风险因子；`resolved`、`rejected` 或 `ignored` 事件再次出现时保留旧记录并新建事件。
- 分数限制在 0–100。单独的新卖家或低价信号不能达到 high/critical；critical 至少
  需要三个独立正向因子。事件文字不构成侵权、违法或假货结论。
- 已保存且超过阈值的 pHash、标题、描述相似度作为独立中性信号；品牌相似度仅为辅助
  信号。单项相似度不会达到 critical，授权白名单仍会降低风险。

## 图片与文本相似度

- 图片使用本地、确定性的 pHash、dHash 和 aHash 等价实现，默认以 pHash 作为主要
  判断；结果包含 0–1 的 Decimal 分数、汉明距离、阈值、置信度和算法版本。
- 图片在解码前后受字节与像素上限约束；校验真实格式，拒绝损坏内容和伪造扩展名，
  应用 EXIF 方向，并将透明图层安全合成到白色背景。原图不会被改写。
- 文本使用 NFKC、大小写折叠、空白/标点和常见规格单位规范化，并组合
  SequenceMatcher、Token Jaccard 与归一化编辑相似度。俄语、英语、中文、数字和型号
  都保持为 Unicode，不做破坏性的 ASCII 转换。
- 空文本保存为 `TEXT_NOT_AVAILABLE`，超长文本按配置安全截断；极短通用词不会产生
  高置信度匹配。
- 结果按“快照 + 比较类型 + 算法 + 版本”幂等保存。`force=true` 更新当前版本记录，
  而不创建无意义重复项；单项失败以结构化错误落库，不中断其余比较或批量任务。
- 私有缓存使用规范化 URL 摘要和内容 SHA-256 命名，记录 MIME、大小、下载时间及 TTL；
  命中时复核大小和内容哈希，并使用同 URL 锁与临时文件原子替换避免竞态和半写文件。

## 示例 CSV

仓库包含 `examples/products.csv`、`examples/seller_snapshots.csv` 和
`examples/seller_snapshots.json`。示例中的域名为不可解析的演示域名，导入过程不会
访问这些 URL。

```bash
curl -X POST http://127.0.0.1:8000/api/products/import \
  -F "upload=@examples/products.csv;type=text/csv"

curl -X POST http://127.0.0.1:8000/api/imports/seller-snapshots/csv \
  -F "upload=@examples/seller_snapshots.csv;type=text/csv"

curl -X POST http://127.0.0.1:8000/api/imports/seller-snapshots/json \
  -H "Content-Type: application/json" \
  --data-binary @examples/seller_snapshots.json
```

导入器校验必填字段、Decimal 金额、带时区时间、来源引用和 CSV 公式前缀。默认按行
使用数据库 savepoint 部分导入，返回成功数、失败数和逐行错误。上传内容受文件名、
扩展名、MIME 和字节数限制，只在内存中解析，不写入或执行上传文件。JSON 小数使用
`Decimal` 解析，raw payload 中的金额保存为精确字符串。

## 证据、报告与申诉草稿

- 证据采集以事件为入口，关联商品、卖家快照和可用的相似度结果。每一步独立执行；
  缺少图片或单项失败会形成结构化错误，不会丢弃其他已经成功的证据。
- 原图只复制不改写；JSON 和文本证据在落盘前递归脱敏。URL 会移除用户信息和查询串。
  保存后记录 SHA-256、MIME、字节数和 UTC 采集时间，读取报告内容时再次校验大小与哈希。
- 对比图使用受限画布和 JPEG 输出，保留原图比例；图片缺失时显示占位说明。图上和
  元数据中的相似度、风险评分均为辅助信号，不构成侵权、假货或违法结论。
- HTML 报告包含报告编号、生成时间、商品和卖家信息、事件时间线、价格快照、相似度、
  授权状态、证据清单及 SHA-256、限制说明和免责声明。动态文本经过脱敏并由 Jinja
  自动转义，报告默认不包含 raw payload。
- PDF 是可选导出。安装 `reportlab` 后可以生成；模块缺失或导出失败时接口仍返回成功
  的 HTML 报告以及明确的 PDF 状态，数据库中不会出现虚假的 PDF 证据。
- 申诉草稿使用中性措辞并明确标注“草稿，系统不会自动提交”。它始终是内部初步草稿，
  不能被直接标记为批准材料；`force=true` 只创建新的不可变版本。
- 非 `force` 请求按事件和产物类型幂等返回已保存版本；所有手工采集、报告和草稿请求
  以及各产物的成功或失败都写入审计日志。

## 人工审核与批准材料包

- 状态机允许：`pending_review → investigating/approved/rejected/ignored`，
  `investigating → approved/rejected/ignored/resolved`，`approved → resolved`，
  `rejected/ignored/resolved → reopened`，以及
  `reopened → investigating/approved/rejected/ignored`。其他转换返回
  `INVALID_STATUS_TRANSITION`，不能绕过服务层直接修改。
- 所有人工动作要求认证 actor、足够长度的备注、幂等键，以及 `expected_version` 或
  `expected_status`。事件通过数据库条件更新同时比较当前状态和版本；成功后版本递增，
  状态更新、专用 review 和审计日志处于同一事务。
- 批准还要求商品和卖家上下文、风险因素、至少一个业务证据、HTML 报告以及全部证据
  哈希完整。所有缺失条件一次返回。critical 默认必须显式二次确认并说明人工核验依据；
  有效白名单卖家必须在备注中说明核验结论。
- 同一事件和幂等键的相同请求返回原 review；相同键配合不同内容返回
  `IDEMPOTENCY_CONFLICT`。条件更新失败返回 `CONCURRENT_MODIFICATION`，不会留下半条
  review。
- 审批历史只追加不覆盖，保留前后状态、actor、actor 类型、理由、备注、请求 ID 和
  安全决策摘要。reject/ignore/resolve/reopen 不删除事件、证据、报告或初步草稿。
- `approved` 状态可以显式生成本地 JSON 材料包。包内包含事件、商品、卖家、人工
  review、报告引用、可选 PDF 引用、SHA-256 manifest、批准版草稿副本和免责声明；
  不包含本地路径、环境配置或密钥，也没有上传/发送代码。

### 并发说明

SQLite 测试使用状态与版本条件更新以及数据库唯一键验证单进程可实现的竞态保护，但
SQLite 的写锁、隔离级别和调度方式不等同于生产环境。正式部署必须使用 PostgreSQL，
并在实际连接池、多 worker、目标隔离级别下重新执行 approve/approve、approve/reject
和材料包并发测试。当前测试结果不得解释为 PostgreSQL 生产并发已经完成压力验证。

当前共享 `ADMIN_API_TOKEN` 只能映射为单一 `shared-admin` 主体。正式部署前必须替换为
可撤销的 OAuth/OIDC 身份认证、独立用户身份和 RBAC；不得为不同人员共享同一长期令牌。

## 管理后台

管理后台位于 `/admin`，使用 PBKDF2 密码哈希、签名会话、HttpOnly/Secure Cookie、
登录限速、CSRF、CSP 和审计日志。所有可写审核动作复用 `ApprovalService`，前端不能
切换 live mode 或直接修改事件状态。生产访问必须通过 HTTPS。

## Dry-run、live mode 与最低价保护

dry-run 会完整计算并记录提议，但绝不能调用真实价格更新端点。未来真实调价要同时
满足：

1. `OZON_LIVE_MODE=true`；
2. `REPRICING_DRY_RUN=false`；
3. 对应价格规则 `enabled=true` 且 `dry_run=false`；
4. 已核对官方端点并配置合法凭据；
5. 提议价不低于商品和规则中的最高有效最低价；
6. 幅度、每日次数、冷却、熔断和并发检查全部通过。

任一条件不满足都必须 fail-closed，并记录不含密钥的原因和审计事件。最低价格不得
通过 API 请求参数绕过。

## 开发和质量命令

```bash
make install
make dev
make test
make lint
make format
make typecheck
make migrate
make migration MSG="change_name"
make docker-up
make docker-down
```

Windows 可运行 `scripts\start.ps1` 和 `scripts\test.ps1`。

## 常见问题

**为什么 live mode 打不开？**
它只能由服务器环境变量启用，并要求凭据和后续已核对客户端。当前阶段没有真实调用。

**为什么生产环境拒绝 SQLite 或短 SECRET_KEY？**
这是启动时的安全门禁，避免把开发配置误用于生产。

**低价是否等于侵权？**
不是。低价只能是一个风险信号，不能单独形成 critical 风险或投诉依据。

**系统会自动提交投诉吗？**
不会。系统可以按显式人工操作生成初步草稿，并在事件人工批准后整理本地材料包，但
不存在提交客户端、上传调用或自动投诉动作。任何提交都必须由人工再次核验，并通过
官方渠道在系统之外完成。

**可以抓取 Ozon 商品页面吗？**
第一版不实现未授权抓取。只接受手工导入或明确授权的数据源。

## 备份与恢复

- Windows 使用 `scripts/backup-windows.ps1` 创建 PostgreSQL dump、storage ZIP、
  文件大小和 SHA-256 清单。
- `scripts/restore-windows.ps1` 默认只恢复到新的测试数据库，并把 storage 解压到隔离
  验证目录；不会自动覆盖生产数据库或正式证据。
- `.env.production` 和 secret 必须单独加密备份，不与业务备份混放。

完整演练步骤见 [`docs/BACKUP_RESTORE.md`](docs/BACKUP_RESTORE.md)。

## 免责声明

本项目是监控、风险分析和运营辅助工具，不构成法律意见，也不能替代对商标、版权、
授权关系和平台规则的人工核实。使用者对数据来源合法性、证据真实性、人工决定和
提交内容负责。不得将低价或相似性分数单独视为侵权结论。

## 第八阶段：模拟调价

第八阶段只提供本地、可解释的 dry-run 计算。`product_costs` 保存采购、物流、
佣金、广告、退货准备、税费和最低利润七项 `Numeric` 成本；最低售价为七项之和，
按 `ROUND_HALF_UP` 舍入到 `0.01`。缺项返回 `INSUFFICIENT_COST_DATA`，币种不同
直接拒绝且不做汇率换算。计算值只可提高商品已有的人工最低价，不能自动降低它。

已实现 `fixed`、`follow_lowest`、`undercut_lowest`、
`match_authorized_seller` 和 `manual` 策略。比较价仅来自同币种、未过期的最新快照；
普通跟价要求最小样本数，并以中位数和偏差阈值过滤异常值。所有结果都保存到
`price_changes`，`applied_price` 始终为空，不会发出网络请求。

第八阶段 API：

- `GET/POST /api/price-rules`
- `PATCH /api/price-rules/{rule_id}`
- `POST /api/price-rules/{rule_id}/enable`
- `POST /api/price-rules/{rule_id}/disable`
- `GET/PUT /api/products/{product_id}/costs`
- `POST /api/products/{product_id}/minimum-price/calculate`
- `POST /api/repricing/simulate/{product_id}`
- `POST /api/repricing/simulate-batch`
- `GET /api/repricing/history`
- `GET /api/repricing/history/{price_change_id}`
- `POST /api/repricing/apply/{product_id}`（始终返回
  `LIVE_REPRICING_NOT_AVAILABLE`）

所有第八阶段写接口都必须显式配置并提交 `X-Admin-Token`；开发环境也不例外。
规则默认关闭且强制 dry-run。数据库唯一索引保护商品幂等键和运行中锁，规则与成本
使用版本号防止陈旧更新。SQLite 测试只验证可实现的唯一约束和事务行为；生产多
worker 并发仍必须在 PostgreSQL 上重新验证。Ozon `update_price` 仅为无可执行路径
的未核验注册表标记，`officially_verified=false`，通用 Ozon 客户端也会拒绝写端点。
当前没有真实调价实现。

## 第九阶段：本地中文管理后台

管理后台默认挂载在 `http://127.0.0.1:8000/admin`，使用 FastAPI、Jinja2、
原生 HTML/CSS 和少量原生 JavaScript，不依赖 Node.js、前端构建链或外部 CDN。
后台提供商品、人工导入、风险事件、证据、报告、审核、成本、最低价、Dry-run
调价规则、Mock Ozon 读取状态和审计日志页面。

管理员密码只从 `ADMIN_PASSWORD_HASH` 读取。可在受控的本地终端生成 PBKDF2 哈希：

```bash
python -c "from app.admin.security import hash_admin_password; import getpass; print(hash_admin_password(getpass.getpass()))"
```

将输出放入未提交的 `.env`，不要把明文密码或哈希提交到 Git。生产环境启用后台时，
缺少密码哈希，或未启用 Secure、HttpOnly Cookie 与 CSRF 防护时会拒绝启动。所有已认证
后台写操作都需要与签名会话绑定的 CSRF token，并写入现有业务审计日志。证据内容仅通过
数据库 ID 的受控路由读取，读取时重新验证大小和 SHA-256，页面不会暴露文件路径。

后台不能切换 `OZON_LIVE_MODE`、`OZON_ALLOW_REAL_NETWORK` 或
`REPRICING_DRY_RUN`。Ozon 手工同步固定使用进程内 `MockTransport`，调价页面仅调用
第八阶段 Dry-run 服务；不存在真实价格修改、自动投诉或外部提交按钮。

## 第十阶段：部署与最终验收

第十阶段新增锁定生产依赖、多阶段非 root Dockerfile、强化 Compose、有限数据库等待、
PostgreSQL advisory migration lock、三层健康检查、Windows 5.1/PowerShell 7 脚本、
备份恢复、PostgreSQL 专项测试、最终 E2E 和供应链扫描配置。

运维文档：

- [Windows 部署](docs/DEPLOYMENT_WINDOWS.md)
- [Docker 部署](docs/DEPLOYMENT_DOCKER.md)
- [PostgreSQL 验证](docs/POSTGRESQL.md)
- [备份与恢复](docs/BACKUP_RESTORE.md)
- [生产安全](docs/SECURITY.md)
- [Ozon API 核验状态](docs/OZON_API_VERIFICATION.md)
- [故障排查](docs/TROUBLESHOOTING.md)
- [最终验收](docs/FINAL_ACCEPTANCE.md)

本阶段仍不启用真实 Ozon 网络或真实调价。`applied_price` 保持为空，
`POST /api/repricing/apply/{product_id}` 保持 fail-closed。只有 Docker、
PostgreSQL、备份恢复和 E2E 在目标 Windows 主机上实际执行后，才能标记为完全验收通过。

## Windows 一键运行版

非技术用户可使用独立的 Windows portable 构建，双击 `OzonBrandGuard.exe` 后首次设置
管理员密码；程序会在本机用户数据目录创建 SQLite 数据库、执行 Alembic migration、
启动只监听 `127.0.0.1:8000` 的服务并打开中文管理后台。使用者无需安装 Python、Docker
或 PostgreSQL。

构建配置、GitHub Actions 下载步骤和安全边界见
[`portable/README.md`](portable/README.md)。此版本会强制关闭真实 Ozon 网络、真实调价、
远程图片下载和同步调度，不接受父进程传入的危险开关覆盖这些默认值。
