# Windows 一键运行版

此目录是在 `phase-10-final-baseline` 之后增加的独立 Windows portable 构建配置，不移动
或覆盖原标签。最终用户只需解压 artifact 并双击 `OzonBrandGuard.exe`；首次运行通过
Windows 对话框设置管理员密码，程序会初始化本地 SQLite、执行 Alembic 迁移并打开中文
管理后台。

## 构建机命令

构建需要 Windows 和 Python 3.12；这些要求只针对构建机，普通使用者不需要安装 Python：

```powershell
.\scripts\build-portable-windows.ps1
```

输出目录：`dist/OzonBrandGuard-portable/`。构建脚本使用 PyInstaller one-file 模式，包含
应用代码、Jinja2 模板、静态资源和 Alembic migrations，并在发布前自动运行 EXE 冒烟
测试。测试故意向父进程写入不安全开关，再确认启动器强制恢复安全值。

## GitHub Actions 获取方式

工作流文件为 `.github/workflows/build-windows-portable.yml`。源码推送到 GitHub 后会在相关
文件变化时自动构建，也可以手工触发：

1. 打开 GitHub 仓库的 **Actions**。
2. 选择 **构建 Windows 一键运行版**，点击 **Run workflow**。
3. 任务通过后，在任务页面底部下载
   **OzonBrandGuard-Windows-Portable** artifact。
4. 解压后双击 `OzonBrandGuard.exe`。

Actions 只有在 EXE 成功启动、SQLite/Alembic 初始化、health、中文管理后台和调价
fail-closed 全部通过后才上传 artifact。artifact 还包含 `启动说明.txt` 和带 SHA-256 的
`build-info.txt`。

## 安全说明

portable 启动器每次运行都会覆盖外部同名环境变量，固定关闭真实 Ozon 网络、真实调价、
未核验 endpoint、远程图片下载和自动同步。服务只绑定 `127.0.0.1`。管理员明文密码只在
首次设置期间存在于当前进程内，配置文件只保存 PBKDF2 哈希和随机生成的本机密钥。
