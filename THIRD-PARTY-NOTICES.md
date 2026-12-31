# 第三方组件与许可

本页记录第三方材料的来源和随附位置，不授予 Snow Novel 自有代码、商标、用户稿件或模型的使用权。锁文件中的发布地址、版本与摘要标识具体发布包。未提供 Git 提交的发布包以该摘要为准。

## 网页

在 `web` 下按 [package-lock.json](web/package-lock.json) 执行 `npm ci` 和 `npm run build`。发布完整的 `dist`，保留站点根路径 `/THIRD-PARTY-NOTICES.txt`。[构建配置](web/vite.config.ts) 从输出模块收集包名、版本和许可原文，另附以下材料。

- [React Compiler Runtime 1.0.0](https://github.com/facebook/react/tree/5c15c1cd3442f28044217703b5625f98c40042ee/compiler/packages/react-compiler-runtime) 的源文件指向[同一提交的根 LICENSE](https://github.com/facebook/react/blob/5c15c1cd3442f28044217703b5625f98c40042ee/LICENSE)。发布包未附该文件，构建读取与原件逐字节一致的 React 19.3.1 许可。
- `@tiptap/pm` 3.35.3 转发 ProseMirror 模块，保留其 LICENSE 及 THIRD_PARTY_LICENSES.md。Vite 8.4.6 和 Rolldown 1.6.0 注入预加载和运行时代码，保留两者随包声明，所列工具依赖不一定进入网页。

图标来自 `lucide-react` 1.96.0，随包 LICENSE 同时保留 Lucide 的 ISC 和部分源自 Feather 的图标的 MIT 声明。字体由浏览器按系统字体栈选择，未分发字体文件。Playwright、TypeScript 等开发工具的 NOTICE 保留在各自的安装包内。

## Python 服务

按 [uv.lock](backend/uv.lock) 执行 `uv sync --locked --no-dev --no-install-project`。下表按 CPython 3.14 环境的包声明分组。保留安装目录 `site-packages/*.dist-info/` 中的 METADATA、licenses、作者名单和随包清单。运行镜像中的路径为 `/app/.venv/lib/python3.14/site-packages/`。

| 许可 | 生产依赖及版本 |
| --- | --- |
| MIT | alembic 1.20.1、annotated-doc 0.0.7、annotated-types 0.8.0、anyio 4.16.0、argon2-cffi 25.1.0、argon2-cffi-bindings 26.2.0、attrs 26.1.0、croniter 8.0.1、fastapi 0.169.0、h11 0.16.0、mako 1.4.3、procrastinate 3.12.0、pydantic 2.14.4、pydantic-core 2.50.5、sqlalchemy 2.0.59、sqlmodel 0.0.53、typing-inspection 0.4.5 |
| BSD-3-Clause | asgiref 3.14.0、click 8.5.1、httpcore 1.0.9、httpx 0.29.0、idna 3.22、markupsafe 3.0.4、pycparser 3.12、python-dateutil 4.0.0、starlette 1.11.2、uvicorn 0.58.0 |
| Apache-2.0 | asyncpg 0.32.0、opentelemetry-api 1.46.2、tzdata 2026.6 |
| LGPL-3.0-only | psycopg 3.3.11、psycopg-binary 3.3.11、psycopg-pool 3.3.4 |
| MPL-2.0 | certifi 2026.11.20 |
| MIT-0 | cffi 2.1.1 |
| MIT AND PSF-2.0 | greenlet 3.5.6 |
| PSF-2.0 | typing-extensions 4.16.0 |
| Apache-2.0 OR BSD-2-Clause | packaging 26.4 |

[队列迁移](backend/migrations/versions/001_core.py) 直接读取 Procrastinate 的 `sql/schema.sql`，未修改上游文件。python-dateutil 另列部分贡献的 Apache 条款及作者。以上 Apache 相关包的已查安装件未附单独 NOTICE。构建工具 uv 0.14.0 由 Dockerfile 单独安装，保留其 MIT 和 Apache-2.0 文件。

## 数据库、镜像及更新

[PostgreSQL 16.10 许可原件](LICENSES/PostgreSQL-16.10.txt) 逐字节保存自[对应版本的 COPYRIGHT](https://github.com/postgres/postgres/blob/REL_16_10/COPYRIGHT)。[Dockerfile](Dockerfile) 的 PostgreSQL 16、Python、Node.js、Nginx 和系统软件来自独立镜像或系统包。构建时记录实际镜像摘要与版本，按所用版本核对数据库许可及系统声明。

更新依赖后重新核对锁文件、运行时清单和输出声明，核实源码修改记录及新增 NOTICE。分发镜像或二进制前，另核目标平台原生库、嵌入依赖、对应源码和适用许可要求，尤其是 psycopg-binary 所带库和 certifi 证书集合。外部模型服务、权重、数据和商业扩展需单独授权。
