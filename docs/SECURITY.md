# 生产安全

## 不可变安全默认值

生产示例和 Compose 默认强制：

```text
OZON_API_ENABLED=false
OZON_ALLOW_REAL_NETWORK=false
OZON_READ_ONLY_MODE=true
OZON_LIVE_MODE=false
REPRICING_DRY_RUN=true
REMOTE_IMAGE_DOWNLOAD_ENABLED=false
```

管理后台不能切换这些值。系统不存在真实调价、自动投诉、自动提交申诉或自动批准路径。
所有端点未完成官方核验，真实 Ozon 同步保持关闭。

## 管理员、会话和代理

- 密码只保存 PBKDF2-SHA256 哈希；最少 16 位并满足四类复杂度。
- `SECRET_KEY`、管理员密码和 `ADMIN_API_TOKEN` 必须相互独立。
- 生产缺少哈希、Secure/HttpOnly Cookie、CSRF、PostgreSQL 或强密钥时拒绝启动。
- 管理后台必须使用 HTTPS；代理负责 TLS 终止、请求体限制和超时。
- `FORWARDED_ALLOW_IPS` 只列出实际代理地址，生产禁止 `*`。
- PostgreSQL 和内部应用端口不得直接暴露公网。

推荐代理限制：上传请求体不超过应用配置的 5 MiB，连接超时 5 秒、读取超时 30 秒；
禁用目录列表和调试页，保留 CSP、X-Frame-Options、nosniff、Referrer-Policy 与
Permissions-Policy。

## 数据安全

storage 不挂载到 `/static`。证据按数据库 ID 读取并重新验证大小和 SHA-256，管理后台
没有删除正式证据或审计日志的接口。HTML 由 Jinja 自动转义，CSV 公式注入、上传大小、
路径穿越、MIME、SSRF、重定向、DNS 和对端 IP 防护继续启用。临时探针和上传临时文件
可清理，正式证据不由普通清理任务删除。

## 日志

日志为 stdout/stderr JSON，包含 request_id、状态和耗时，不记录请求体、Cookie、
Session、Authorization、API Key、密码或证据二进制。敏感键和值会递归脱敏。
生产禁止 DEBUG，Docker 负责轮换。默认不连接外部付费监控；如未来接入 Sentry 或
Prometheus，必须单独审查数据最小化和认证。

## 依赖与供应链

生产依赖在 `requirements.lock` 中精确固定。定期更新流程：

1. 在隔离分支更新直接依赖。
2. 重新生成并人工审查完整 lock。
3. 执行 `pip-audit -r requirements.lock`。
4. 执行 `bandit -r app scripts -c pyproject.toml`。
5. 运行全部 Pytest、Ruff、MyPy、Alembic 和 PostgreSQL 测试。
6. 构建新镜像并记录基础镜像、工具版本和扫描日期。

Critical/high 漏洞会阻断生产发布；不能为了消除报告而盲目升级不兼容版本。

## 已知限制

当前后台是单一管理员身份和有时限的签名 Cookie，不是可撤销的 OIDC/RBAC 系统。
正式多人使用前需要身份提供商、独立账号、MFA、会话撤销和角色权限。默认单 worker；
横向扩展前需要拆分调度器并增加共享锁。
