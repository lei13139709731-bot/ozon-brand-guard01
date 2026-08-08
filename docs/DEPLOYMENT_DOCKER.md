# Docker 与 Compose 部署

## 设计

Dockerfile 使用固定的 Python 3.12.13 slim-bookworm 镜像和多阶段 wheel 构建。
生产层只安装 `requirements.lock` 的精确版本，使用 UID/GID 10001 的非 root 用户，
不包含 Git、测试、`.env`、本地数据库、storage 或缓存。入口脚本有限等待数据库，
取得 PostgreSQL advisory lock 后执行 `alembic upgrade head`，迁移失败时不会启动
Uvicorn。Uvicorn 使用单 worker、无 reload、exec 形式启动，SIGTERM 可正常传递。

Compose 包含：

- `postgres`：固定 PostgreSQL 17.6 Alpine、命名数据卷、健康检查、无宿主端口。
- `app`：等待数据库健康、只读根文件系统、`cap_drop: ALL`、
  `no-new-privileges`、64 MiB `/tmp`、storage 命名卷。
- 内部 `backend` 网络：默认不提供容器外网出口。

两个服务都使用 `unless-stopped` 和 Docker `json-file` 日志轮换（10 MiB、5 个文件）。
没有 privileged、Docker socket、host network 或 PostgreSQL 公网端口。

## 配置和启动

```bash
cp .env.production.example .env.production
# 在受控编辑器中填写空白敏感项，保持所有安全开关不变
docker compose --env-file .env.production config
docker compose --env-file .env.production build --pull
docker compose --env-file .env.production up -d
docker compose --env-file .env.production ps
```

数据库凭据、应用签名密钥、管理员哈希和 API 管理令牌只来自服务器环境变量。
Compose 强制关闭真实 Ozon 网络、真实调价和远程图片下载，管理后台不能修改这些值。

## 健康、日志和关闭

```bash
curl --fail http://127.0.0.1:8000/health/live
curl --fail http://127.0.0.1:8000/health/ready
docker compose --env-file .env.production logs --tail 200 app
docker compose --env-file .env.production logs --tail 200 postgres
docker compose --env-file .env.production down
```

不要使用 `down -v`，除非已经完成并验证备份且明确要销毁全部数据库和 storage。

## Worker 与升级策略

默认单 worker 是有意选择：当前调度器为进程内组件，多 worker 会重复调度。扩容前应把
调度器拆成独立服务，并使用共享分布式锁。升级前先备份，在独立数据库演练迁移，再构建
新镜像。多个应用副本同时启动时，迁移脚本的 advisory lock 会串行化迁移；它不能替代
变更审查和维护窗口。
