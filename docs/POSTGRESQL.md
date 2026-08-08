# PostgreSQL 生产验证

## 配置

生产只支持 `postgresql+asyncpg://`。数据库用户应仅拥有本应用数据库所需权限，不应是
超级用户。PostgreSQL 不映射宿主端口，只能通过 Compose 内部网络访问。

```dotenv
POSTGRES_DB=ozon_brand_guard
POSTGRES_USER=ozon_guard
POSTGRES_PASSWORD=<独立强密码>
DATABASE_URL=postgresql+asyncpg://ozon_guard:<URL编码密码>@postgres:5432/ozon_brand_guard
```

## 迁移

容器启动只执行向前迁移。生产 downgrade 必须在维护窗口、已验证备份和人工审批后单独
进行，入口脚本从不执行 downgrade 或删除数据库。

在一次性测试数据库执行完整往返：

```bash
export DATABASE_URL='postgresql+asyncpg://.../ozon_guard_phase10_test'
alembic upgrade head
alembic downgrade base
alembic upgrade head
alembic check
```

`alembic check` 输出 `No new upgrade operations detected.` 才表示模型与迁移无漂移。

## PostgreSQL 专项测试

目标数据库名称必须以 `_phase10_test` 结尾，测试会执行 destructive downgrade：

```powershell
$env:PHASE10_POSTGRES_URL = "postgresql+asyncpg://.../ozon_guard_phase10_test"
.\.venv\Scripts\pytest.exe -m postgres tests\postgres -v
```

测试覆盖空库升级、Numeric(18,2)、JSON、UTC timezone、索引、外键、条件审批更新、
调价幂等键、同步活动锁和事务回滚。SQLite 结果不能代替这些测试。

## 故障与恢复

`/health/live` 只反映进程；数据库断开时 `/health/ready` 返回 503，且不会要求 Ozon
网络。数据库恢复且迁移版本正确后 readiness 自动恢复。排查时检查：

```bash
docker compose --env-file .env.production exec -T postgres pg_isready
docker compose --env-file .env.production logs --tail 200 postgres
docker compose --env-file .env.production logs --tail 200 app
```

不要在日志、工单或命令截图中暴露完整 `DATABASE_URL`。
