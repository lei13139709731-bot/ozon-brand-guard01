# Ozon API 官方核验状态

状态记录日期：2026-07-30。

本阶段没有把任何 endpoint 标记为已通过官方核验，也没有访问真实 Ozon 账户。唯一
记录的官方文档入口是 [Ozon Seller API 官方文档](https://docs.ozon.ru/api/seller/en/)；
入口链接不等于对具体方法、路径、版本和请求体完成核验。

| 能力 | 代码标记 | 官方核验 | 核验日期 | 只读 | 允许真实调用 |
|---|---|---:|---|---:|---:|
| 自有商品列表 | `TODO_VERIFY_WITH_OFFICIAL_DOCS:PRODUCT_LIST` | 否 | 无 | 是 | 否 |
| 商品详情 | `TODO_VERIFY_WITH_OFFICIAL_DOCS:PRODUCT_INFO` | 否 | 无 | 是 | 否 |
| 自有商品价格读取 | `TODO_VERIFY_WITH_OFFICIAL_DOCS:PRICE_LIST` | 否 | 无 | 是 | 否 |
| 自有商品库存读取 | `TODO_VERIFY_WITH_OFFICIAL_DOCS:STOCK_LIST` | 否 | 无 | 是 | 否 |
| 价格更新 | `TODO_VERIFY_WITH_OFFICIAL_DOCS:PRICE_UPDATE` | 否 | 无 | 否 | 否 |

所有占位路径都不可执行，`officially_verified=false`。Mock endpoint 只存在于进程内
测试合约，不能被当作官方接口。第三方博客、SDK 源码或抓包结果不能作为官方核验依据。

在未来核验前必须保持：

- `OZON_ALLOW_REAL_NETWORK=false`
- `OZON_READ_ONLY_MODE=true`
- `OZON_LIVE_MODE=false`
- `REPRICING_DRY_RUN=true`

因此系统仍可完成手工导入、本地检测、相似度、证据、报告、人工审批和调价模拟，但
不会进行真实同步或价格更新。
