# Snow Novel

面向长篇中文创作的写作与审阅工作台。可整书导入 TXT，也可从空书开始写。正文按版本保存，资料整理与审阅分队列执行。部署默认关闭模型外发，写作、历史、导入和导出可独立运行。

参见[第三方组件、版本与许可](THIRD-PARTY-NOTICES.md)。部署后可从站点根路径 `/THIRD-PARTY-NOTICES.txt` 查阅网页所用组件的原始声明。

## 在自有 Linux 主机启动

准备 Docker Engine、Compose 插件、同源域名与 TLS 证书、独立加密的原件和数据库存储、境内备份盘。先按[运行手册](ops/README.md)创建全新目录、配置凭据和证书。在仓库根检查配置，构建和启动。

```sh
docker compose --profile maintenance config --quiet
docker compose --profile maintenance build --pull
docker compose up -d --wait --wait-timeout 180
docker compose ps -a
```

访问配置的 HTTPS 域名，注册测试账号，创建新书并保存一章。部署包含 Nginx、React 19、Python 3.14 API、PostgreSQL 16、迁移、分发器和两条后台队列。默认只在本机发布 443。对外开放前先完成恢复演练和权限检查。

## 在独立环境验证

使用 Python 3.14、uv、PostgreSQL 16 全套命令行工具、Node.js 24、npm、Bash、curl 和 OpenSSL。用普通用户执行。每个测试入口自行新建临时数据库和私有目录，只监听独立 Unix 套接字，退出时停库。测试产生的文件留在 `SNOW_TEST_PARENT` 指定的专用目录，默认使用系统临时目录。只使用合成输入。

```sh
cd backend
uv lock --check
uv sync --locked
. .venv/bin/activate
ruff check . ../ops
cd ..
bash ops/ci.sh backend
bash ops/ci.sh recovery
cd web
npm ci
npm test
npm run build
npx playwright install chromium
cd ..
PW_CHANNEL=chromium bash ops/ci.sh browser
```

Linux 新机可能还需系统浏览器依赖，CI 使用 `npx playwright install --with-deps chromium`。浏览器测试会另起 API、分发器、交互和批量 worker。断网、冲突、编辑操作及导入读回走真实浏览器。测试中的合成输入法事件和隔离 HTTP 替身只能验证工程行为。真人中文输入、真实长稿、模型质量和费用须另行核验。

## 服务边界

| 服务 | 激活后端虚拟环境后在 backend 下运行 | 运行凭据 |
| --- | --- | --- |
| 迁移 | `python -m alembic upgrade head`，随后 `python -m alembic check` | MIGRATION_URL |
| API | `python -m uvicorn app.main:app --no-access-log` | DATABASE_URL、PRIVATE_STORAGE |
| 分发器 | `python -m app.queue dispatch` | QUEUE_URL |
| 交互任务 | `python -m app.queue interactive` | DATABASE_URL、QUEUE_URL |
| 批量任务 | `python -m app.queue batch` | DATABASE_URL、QUEUE_URL |

API 和队列分别使用受限的 `snow_app` 和 `snow_queue`。每次写入需要 `X-Snow-Novel: 1`，客户端可用 `X-Snow-User` 防止切换账号后串写。保存请求携带操作 UUID、基础版本和稳定段号。偏移按 Unicode 码点计，结束位置不含在内。导入支持 UTF-8 和 GB18030，文件上限 64 MiB，分片 512 KiB，分段上限 4 MiB。原件下载保留原字节，TXT 导出为 UTF-8，ZIP 包含快照、计划历史与审阅记录。

写作变更与待办同事务落库。分发器在同一连接写入队列和回执。停机期间未核清的外部调用需先对账。参见[模型许可与用量](backend/app/editorial/OPERATIONS.md)和[部署、升级与恢复](ops/README.md)。
