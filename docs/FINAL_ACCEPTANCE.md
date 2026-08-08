# 最终验收

## Windows 最终操作顺序

以下步骤必须按顺序在安装了 Docker Desktop 的 Windows 验收机上执行。真实凭据只写入
未提交的 `.env.production` 或当前 PowerShell 进程，不要粘贴到命令历史、日志或工单。

1. 从 Docker 官方渠道安装 Docker Desktop，并选择 Linux containers。
2. 安装完成后重启 Windows。
3. 运行 `docker --version` 和 `docker compose version`，两条命令都必须成功。
4. 执行 `Copy-Item .env.production.example .env.production`，在受控编辑器中填写环境文件。
5. 执行 `.\scripts\generate-secret.ps1`，把生成的 `SECRET_KEY` 安全合并到环境文件。
6. 执行 `.\scripts\generate-admin-password-hash.ps1`，只保存管理员密码哈希。
7. 先执行 `docker compose --env-file .env.production build --pull app`，再执行
   `docker compose --env-file .env.production up -d postgres` 启动 PostgreSQL。
8. 执行
   `docker compose --env-file .env.production run --rm --no-deps --entrypoint python app /app/scripts/migrate.py`
   完成 Alembic 向前迁移；失败时停止验收。
9. 执行 `docker compose --env-file .env.production up -d app` 启动应用。
10. 检查 `http://127.0.0.1:8000/health/live` 返回 200。
11. 检查 `http://127.0.0.1:8000/health/ready` 返回 200 且迁移、存储和配置均安全。
12. 配好本机/内网 HTTPS 反向代理后登录 `/admin` 中文管理后台；不能为登录临时关闭
    Secure Cookie 或 CSRF。
13. 按下方“PostgreSQL 专项测试”在独立、可丢弃、名称以 `_phase10_test` 结尾的数据库运行
    integration tests。
14. 按下方“最终 E2E”完成本机容器验收；测试目标必须是专用可丢弃数据库。
15. 执行 `python -m pip install pip-audit bandit`，然后执行 `pip-audit`。
16. 执行 `bandit -r app`；Critical/high 问题会阻断部署。
17. 执行 `.\scripts\backup-windows.ps1`，核对 dump、storage ZIP、大小和 SHA-256 清单。
18. 执行 `.\scripts\restore-windows.ps1 -DatabaseBackup <dump> -StorageBackup <zip> -ConfirmRestore`
    恢复到新的测试数据库，绝不覆盖生产库。
19. 再次检查 `/health`，确认 `real_network_allowed=false`、`ozon_read_only=true` 和
    `live_mode=false`，即真实 Ozon 网络仍关闭。
20. 执行一次 dry-run 模拟并检查 `applied_price=null`、`external_requests=0`，确认 apply API
    仍返回 `LIVE_REPRICING_NOT_AVAILABLE`，即真实调价仍关闭。

## 自动化入口

本地质量门禁：

```powershell
.\scripts\test-windows.ps1
```

PostgreSQL 专项测试：

```powershell
$bytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$rng.Dispose()
$env:POSTGRES_PASSWORD = [Convert]::ToBase64String($bytes)
[Array]::Clear($bytes, 0, $bytes.Length)
try {
  docker run -d --name ozon-phase10-postgres-test `
    -e POSTGRES_PASSWORD `
    -e POSTGRES_USER=ozon_phase10 `
    -e POSTGRES_DB=ozon_guard_phase10_test `
    -p 127.0.0.1:55432:5432 postgres:17.6-alpine
  for ($attempt = 1; $attempt -le 30; $attempt++) {
    docker exec ozon-phase10-postgres-test pg_isready -U ozon_phase10 -d ozon_guard_phase10_test
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 2
  }
  if ($LASTEXITCODE -ne 0) { throw "PostgreSQL 测试容器未就绪" }
  $encodedPassword = [Uri]::EscapeDataString($env:POSTGRES_PASSWORD)
  $env:PHASE10_POSTGRES_URL = "postgresql+asyncpg://ozon_phase10:${encodedPassword}@127.0.0.1:55432/ozon_guard_phase10_test"
  .\.venv\Scripts\pytest.exe -m postgres tests\postgres -v
  if ($LASTEXITCODE -ne 0) { throw "PostgreSQL 专项测试失败" }
}
finally {
  docker rm --force ozon-phase10-postgres-test 2>$null
  Remove-Item Env:PHASE10_POSTGRES_URL, Env:POSTGRES_PASSWORD -ErrorAction SilentlyContinue
}
```

测试夹具会执行 upgrade head、downgrade base、再次 upgrade head 和 `alembic check`，并在
`finally` 中把专用测试库清回 base、恢复原环境变量、关闭全部 SQLAlchemy engine。若测试
中断，应人工删除上述测试容器；不要把这个流程指向含业务数据的数据库。

最终 E2E 仅允许指向本机和专用可丢弃数据库。先完成备份/恢复演练，再设置：

```powershell
$env:PHASE10_E2E_BASE_URL = "https://localhost"
$env:PHASE10_E2E_ADMIN_API_TOKEN = "<受控令牌>"
$env:PHASE10_E2E_ADMIN_PASSWORD = "<仅当前进程>"
$env:PHASE10_E2E_ALLOW_MUTATION = "YES_ON_DISPOSABLE_DATABASE"
$env:PHASE10_BACKUP_MANIFEST = "C:\...\manifest.json"
$env:PHASE10_RESTORE_VERIFIED = "YES"
.\.venv\Scripts\pytest.exe -m e2e tests\e2e -v
```

验收完成后立即清除当前进程的敏感环境变量。不要把值写入脚本或命令历史。

## 当前机器的待执行项

若本机没有 Docker CLI、Docker Desktop 或 PostgreSQL，PostgreSQL 专项测试、镜像构建、
Compose 启动、容器健康检查、最终 E2E、备份和恢复演练必须记录为
`NOT EXECUTED - environment unavailable`。如果 PyPI/网络不可用，`pip-audit` 和 Bandit
必须记录为 `NOT EXECUTED - environment/network unavailable`，不能写成通过。此时最终
部署状态只能是：**代码完成，Docker/PostgreSQL实机验收待执行**。

## 本次代码验收记录（2026-08-08）

- Pytest：332 passed、0 failed、5 conditional skipped；跳过项仅为 1 个最终容器 E2E 和
  4 个 PostgreSQL 实机用例。
- 覆盖率：86.02%，高于 85% 门槛。
- Ruff、Ruff format、MyPy：通过。
- 本地 SQLite 的 Alembic `upgrade head`、`current`、`check` 和 schema drift：通过；这不
  代表 PostgreSQL 实机迁移已通过。
- pip-audit 2.9.0：扫描精确版本的 `requirements.lock` 后未发现已知漏洞。扫描最初发现
  Pillow 12.2.0 的 13 项已知漏洞，已升级并锁定到修复版 12.3.0 后复扫通过。
- Bandit 1.8.6：扫描 `app` 和 `scripts` 后无未处理问题。PBKDF2 算法标识和被生产校验
  明确拒绝的开发哨兵值使用定点 B105 说明，没有全局关闭硬编码密码规则。
- Docker CLI、Docker Compose 和本机 PostgreSQL：不可用。因此 Docker build、Compose
  up、PostgreSQL integration tests、容器健康检查、最终 E2E、备份和恢复演练均未执行。
- 当前结论：**代码完成，Docker/PostgreSQL实机验收待执行**，不得标记为完全生产验收通过。

## E2E 覆盖

自动化流程验证 readiness、安全开关、管理员登录、商品创建、两批快照导入、检测、
文本/本地相似度、证据、HTML 报告、申诉草稿、人工调查与批准、批准材料包、成本、
最低售价、dry-run 规则、模拟价格、`applied_price=null`、apply API fail-closed、
审计日志，以及备份清单和独立恢复完成标记。

禁止使用真实 Ozon 凭据、真实账户、真实价格更新、网页抓取、自动投诉或自动提交。

## 人工检查

1. `docker compose config` 无 privileged、host network、Docker socket 和数据库端口。
2. 镜像以非 root 用户运行，应用根文件系统只读。
3. PostgreSQL 从空库 upgrade、downgrade base、再次 upgrade 和 drift 检查通过。
4. 停止 PostgreSQL 时 readiness 变为 503；恢复后自动回到 200。
5. 代理只信任明确地址，HTTPS、TLS、请求体限制和超时生效。
6. 管理后台无真实调价、自动投诉、删除证据或删除审计日志按钮。
7. `pip-audit`、Bandit、Ruff、MyPy、Pytest 和密钥扫描结果已保存为脱敏摘要。

## 状态判定

- 所有本地和 Docker/PostgreSQL/E2E 检查实际通过：完全验收通过。
- 代码与静态检查完成，但机器无 Docker/PostgreSQL：代码完成，Docker/PostgreSQL
  实机验收待执行。
- 任何 critical/high 漏洞、迁移失败、安全开关异常或真实外部副作用：阻断问题未解决。
