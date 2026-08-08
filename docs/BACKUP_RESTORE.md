# 备份与恢复

## Windows 手工备份

```powershell
.\scripts\backup-windows.ps1
```

脚本使用 UTC 时间戳创建新的 `backups/backup-YYYYMMDD-HHMMSSZ`，绝不覆盖旧备份。
内容包括 PostgreSQL custom-format dump、storage ZIP 和记录文件大小/SHA-256 的
`manifest.json`。数据库密码只在 PostgreSQL 容器内部通过环境变量使用，不输出到
终端。`.env.production` 不进入业务备份。

默认不删除任何备份或正式证据。只有操作者同时给出保留天数和显式清理开关时才清理
旧备份目录：

```powershell
.\scripts\backup-windows.ps1 -RetentionDays 90 -PruneOldBackups
```

敏感配置必须由用户使用组织批准的加密工具单独备份，并与业务备份分开保存。

## 默认安全恢复演练

恢复前先备份当前数据库。脚本默认恢复到新测试数据库，拒绝生产数据库名称：

```powershell
.\scripts\restore-windows.ps1 `
  -DatabaseBackup .\backups\backup-...\database-....dump `
  -StorageBackup .\backups\backup-...\storage-....zip `
  -TargetDatabase ozon_guard_restore_drill `
  -ConfirmRestore
```

脚本会拒绝已存在的目标数据库，执行 `pg_restore --exit-on-error`，运行向前迁移并核对
Alembic head。storage 只解压到 `work/restore-validation/`，不会覆盖正式证据卷。
恢复失败返回非零状态，不会输出“成功”。

## 人工核验

1. 对照 `manifest.json` 重新计算 dump 和 ZIP 的 SHA-256。
2. 在恢复测试数据库检查表数量、关键索引、金额精度和审计记录。
3. 检查 `/health/ready`、管理员登录和只读安全开关。
4. 抽样读取证据，并与数据库 SHA-256 比对。
5. 只有业务、数据库和安全负责人共同批准后，才能安排生产恢复维护窗口。

生产覆盖恢复不由脚本自动完成。这样可以避免误操作摧毁正式数据库或不可变证据。
