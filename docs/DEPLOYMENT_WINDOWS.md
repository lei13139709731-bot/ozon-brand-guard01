# Windows 部署

## 支持范围

- Windows 10/11 或 Windows Server，Windows PowerShell 5.1 或 PowerShell 7。
- Docker Desktop（Linux containers）和 Docker Compose v2。
- 管理后台生产访问必须经过本机或受控反向代理的 HTTPS；Compose 默认仅绑定
  `127.0.0.1:8000`，不能直接暴露到公网。

## 首次安装

```powershell
Set-Location C:\path\to\ozon-brand-guard
.\scripts\setup-windows.ps1
```

首次运行会从 `.env.production.example` 创建未填写的 `.env.production` 并停止，不会
生成弱密码，也不会启动服务。随后执行：

```powershell
.\scripts\generate-secret.ps1
.\scripts\generate-admin-password-hash.ps1
```

两个脚本分别把结果写入受 `.gitignore` 保护的临时文件，不在终端显示密钥或管理员
明文密码。手工将结果合并到 `.env.production`，另行生成至少 24 字符的
`ADMIN_API_TOKEN` 和至少 16 字符的 PostgreSQL 强密码。若密码包含 URL 特殊字符，
`DATABASE_URL` 中必须使用 URL 编码后的密码。

密码策略：至少 16 位，同时包含大写字母、小写字母、数字和符号；禁止
`admin/admin`、项目名、用户名或泄露密码。轮换时重新运行哈希脚本、更新
`.env.production` 并重启应用。`SECRET_KEY` 与管理员密码必须独立轮换。

## 启动、测试和停止

```powershell
.\scripts\start-windows.ps1
.\scripts\test-windows.ps1
.\scripts\stop-windows.ps1
```

启动脚本会检查 Docker Desktop、Docker 引擎、Compose v2、环境文件、安全开关、
端口、Compose 配置、PostgreSQL 健康状态和 `/health/ready`。任何一步失败都会返回
非零状态并提供中文说明。停止脚本不会删除数据库或 storage 卷。

## 本地 HTTPS

生产后台要求 Secure Cookie。直接使用 `http://127.0.0.1:8000/admin` 时浏览器不会
发送 Secure Cookie。应由 Caddy、Nginx 或企业反向代理在本机/内网终止 TLS，并把流量
转发到回环地址。只把实际代理地址写入 `FORWARDED_ALLOW_IPS`，禁止设置为 `*`。

## Windows 验收命令

```powershell
docker compose --env-file .env.production config
docker compose --env-file .env.production build --pull
docker compose --env-file .env.production up -d
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
docker compose --env-file .env.production logs --tail 200 app
```

若 Docker Desktop 未安装，先完成代码、Python 测试和静态配置检查；不得把 Docker
构建或 PostgreSQL 验收标记为已通过。
