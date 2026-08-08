# 故障排查

## Docker 不可用

运行 `docker info` 和 `docker compose version`。若找不到命令，安装 Docker Desktop；
若服务端版本为空，启动 Docker Desktop 并确认使用 Linux containers。

## Compose 配置失败

```powershell
docker compose --env-file .env.production config
```

常见原因是空白 `SECRET_KEY`、`ADMIN_API_TOKEN`、`ADMIN_PASSWORD_HASH`、
`POSTGRES_PASSWORD` 或 `DATABASE_URL`。不要把真实值发到工单或聊天中。

## 端口占用

Compose 默认绑定 `127.0.0.1:8000`。修改 `.env.production` 的 `APP_PORT`，或停止
占用进程；不要改成 `0.0.0.0` 直接暴露管理后台。

## Readiness 返回 503

查看安全响应中的 `database`、`migration`、`storage_status` 和 `configuration`：

- database unhealthy：检查 PostgreSQL 容器和内部网络。
- migration outdated/unavailable：查看应用迁移日志，不要绕过入口脚本。
- storage unwritable：检查命名卷和 UID 10001 权限。
- configuration unsafe：恢复生产安全开关、Secure Cookie、CSRF 和非 DEBUG 日志。

`/health/live` 正常而 `/health/ready` 失败表示进程仍在，但不能接收生产流量。

## 管理员无法登录

确认通过 HTTPS 访问；Secure Cookie 不会通过 HTTP 发送。检查管理员哈希格式、时间、
反向代理和 Cookie 域，不要临时关闭 Secure、HttpOnly 或 CSRF。连续失败会触发限速。

## 迁移锁超时

检查是否有另一个应用实例正在迁移。不要同时手工执行 migration。确认后等待旧实例
结束，或在维护窗口排查 PostgreSQL 会话；禁止直接删除表或迁移版本记录。

## 查看日志

```bash
docker compose --env-file .env.production logs --tail 200 app
docker compose --env-file .env.production logs --tail 200 postgres
```

日志中不应出现完整数据库 URL、密码、Token、Cookie 或证据内容。如发现泄露，立即
停止服务、轮换相关密钥并保存脱敏后的事件记录。

## 备份或恢复失败

检查备份目录空间、容器健康、dump SHA-256 和目标测试数据库是否已存在。恢复脚本故意
拒绝生产数据库名和已有目标。不要删除原备份，也不要把失败恢复标记为成功。
