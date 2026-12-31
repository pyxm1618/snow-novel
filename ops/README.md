# 单机部署、升级与恢复

## 首次安装

在境内自管 Linux 主机上使用 Docker Engine 和带构建插件的 Docker Compose。以下命令在仓库根用有 Docker 管理权限的运维账号执行。选定已验证提交并保持工作树干净。示例采用标准 rootful Docker、PostgreSQL 16 Debian 镜像与 UID/GID 999。先核实主机映射、镜像来源和数据库修补版。数据库专供本应用，在主机上只通过共享 Unix 套接字通信。

1. 准备同源域名和对应证书，证书续期由主机负责。准备加密文件系统，数据库、原件、WAL、备份、恢复和 Docker 数据目录都要覆盖。WAL 与联合备份应在境内独立故障域，远程挂载启用传输加密和访问控制，支持原子硬链接和同步落盘。用 `findmnt` 核实挂载源、容量、加密和权限。脚本写入可直接读回的文件，磁盘和备份加密由基础设施提供。未挂载、密钥未托管或权限不清楚时停止上线。
2. 复制 [.env.example](../.env.example) 到新的 `.env`。只填裸域名、监听 IP 和绝对路径。路径使用简单英文、数字、点、下划线或连字符。四个目录必须互不嵌套，父目录已挂载并存在，叶目录均未创建。仅首次安装执行下面的初始化。示例使用模板的目录，若有改动同步替换参数。凭据只生成在主机的受限目录。

```sh
set -eu
test ! -e .env && test ! -L .env || exit 1
cp .env.example .env
chmod 0600 .env
${EDITOR:-vi} .env
sudo sh ops/provision.sh /srv/snow /mnt/snow-archive/wal /mnt/snow-backup/bundles /mnt/snow-recovery/drills
```

3. 把证书链和私钥分别放入 `SNOW_ROOT/secrets/fullchain.pem` 和 `SNOW_ROOT/secrets/privkey.pem`，仅 root 可读。四个数据库凭据文件由初始化脚本生成，仅容器对应 UID 可读。用独立加密托管保存配套数据库凭据、TLS、许可配置与恢复权限，记录有效版次。禁止把这些文件放在版本库或镜像上下文。重新生成文件不会修改已存在的数据库角色口令。
4. 构建和启动。先用默认的本机监听。数据库健康后执行迁移和结构比对。迁移非零退出时其他业务进程不会启动。确认服务健康后在浏览器访问所配置域名。下面的域名请替换为实际值。

```sh
docker compose --profile maintenance config --quiet
docker compose --profile maintenance build --pull
docker compose up -d --wait --wait-timeout 180
docker compose ps -a
docker compose exec -T web nginx -t
curl -fsS --resolve novel.example.com:443:127.0.0.1 https://novel.example.com/api/health
docker compose exec -T -u postgres db sh -ec 'export PGPASSWORD="$(cat /run/secrets/snow_admin)"; exec psql -Xw -U postgres -d snow -v ON_ERROR_STOP=1' < ops/health.sql
```

只开放 HTTPS。首次通过私网或受限来源测试，核准注册开放范围后才把 `SNOW_LISTEN` 改到指定的服务器 IP，并用 `docker compose up -d --no-deps --force-recreate web` 生效。换证也重建 web。Nginx 按客户端 IP 限制认证请求与并发，只接受本站的浏览器来源，转发请求上限 32 MiB。外层网络如另有代理，须独立核验限流使用真实来源，避免整站共用同一限额。保持访问日志、请求体、查询、连接串、提示和模型原答采集关闭。Compose 关闭数据库、业务与迁移进程的容器日志。排障通过健康状态、任务状态和隔离环境复现，避免打印环境、请求及数据库行。

## 运行检查

- `/api/health` 仅检查 API 进程。确认迁移退出码为 0，运行角色的超级用户、绕过行级权限、建库、建角色和继承所有者五项均为 false，缺少强制行级权限的查询无结果。检查两条队列的心跳和最老待办，连续失败、积压、归档滞后、证书过期和磁盘不足需告警。检查 WAL 归档成功时间，不自动删除失败分段。
- 用两个独立合成账号注册、保存、刷新、恢复历史、导入跨分片文件、下载原件和导出。逐章比对目录和段落，再验证另一个账号拿不到下载或历史。断网后恢复输入并检测版本冲突。核验关停后台时写作仍可用，重启后去重追上。长时间中断后的 `uncertain` 先对账，禁止手动重放未知费用。
- 默认两个 worker 只连内部网络，API 没有模型密钥。确需受控调用时先按[模型运行手册](../backend/app/editorial/OPERATIONS.md)核实作品、用途、服务条款、地域、额度与时效。在主机 secrets 目录单独配置 `model-policy.json` 与 `model-key`，所有者 999，模式 0400。网络侧只允许已批准的 HTTPS 目的端。确认后额外使用 `docker compose -f compose.yaml -f ops/model.yaml up -d`。撤销时先停相关 worker，再按基础配置重新创建 API 与两个 worker。不要把密钥发给 API、浏览器、CI 或分发器。
- 每次发布记录 git SHA、Compose 配置与权限、前后端锁文件、镜像 ID 和来源摘要，保存已验证镜像的独立加密副本。基础镜像使用维护中的版本标签，重新构建可能拉到不同修补版。切换前核对已批准镜像，恢复沿用备份匹配的版本。单机方案仍有主机故障窗口。

## 联合备份

使用专用集群。禁止附加其他业务库或独立表空间。持续 WAL 归档由数据库进程执行。另在每次迁移前和运营约定的维护窗口制作联合备份。先冻结发布，确认服务使用当前检出的版本，等待上传和可安全完成的任务结束，停写并避免其他数据库客户端接入。备份时数据库保持运行。

```sh
set -eu
release=$(git rev-parse HEAD)
id="snow-$(date -u +%Y%m%dT%H%M%SZ)"
docker compose stop web api dispatch interactive batch
docker compose run --rm --no-deps backup backup "/vault/$id" --release "$release"
```

记下批次名、终端返回的独立清单 SHA-256、恢复点名、时间、部署版本和托管密钥版本。把清单摘要放在独立受保护记录中。任何失败都保留原库、原卷和本次目录，排查后换新批次。普通备份完成后用 `docker compose start api dispatch interactive batch web` 恢复原版，并检查健康。升级窗口按下节先演练恢复。

备份使用 [PG16 基础备份与 WAL](https://www.postgresql.org/docs/16/continuous-archiving.html) 建命名恢复点，核验基础清单、所需归档段、权限和业务表指纹。清单包括账号与书、章序、历次正文、作者操作、撤权、队列和模型记账。原件按库内导入表核对分片序号、大小、每片散列与完整有效文件的 SHA-256。失败、未完成和已发布的导入分别记录。缺片、未知文件、链接、清单不符或并发写入均应调查。不要用清单反推删除规则。

## 隔离恢复、升级与回退

在独立隔离机准备同版镜像、四个路径配置、匹配的数据库管理员凭据和只读备份源。恢复容器不接入业务网络、生产数据库套接字和实时原件。可在当前主机做预演，正式灾备要从独立备份在另一故障域实测。输入上一步保存在独立记录中的批次名和校验值。目标目录必须全新。

```sh
set -eu
read -r -p '备份批次名 ' id
read -r -p '独立清单 SHA-256 ' checksum
attempt="verify-$(date -u +%Y%m%dT%H%M%SZ)"
docker compose run --rm --no-deps restore restore "/vault/$id" "/recovery/$attempt" --checksum "$checksum"
```

恢复先验证校验值、原件、WAL 和基础备份，再复制到新目录。在私有套接字上回放到命名点，确认恢复完成，比较业务表、原件、撤权、目录与历史，最后停库。保留该目录下的 `pgdata`、`objects` 与受限恢复日志。失败的路径不能复用。演练记录实际恢复点、备份和恢复秒数、跨机取回耗时、逐章人工核对和权限结果。仅对校验通过的联合批次报告可恢复性。新产生的 WAL 没有同一时点的原件与授权清单时，不能承诺恢复到任意时刻。

**升级**　已完成联合备份和隔离恢复后，在停写状态下切到审核过的新版本。构建新镜像，执行 `docker compose up -d --wait --wait-timeout 180`，复核迁移退出码、版本、两条队列和合成账号回归。验证前保持外部入口关闭。不要跨 PostgreSQL 大版本直接复用数据目录。

**回退**　迁移失败或新版本出现数据异常时保持停写。保全故障现场，单独保留恢复点以后的作者操作和待对账记录。禁止原地覆盖、清卷、删表或强制降级。从最新已验收的联合批次再恢复到新目录。让旧版本的 `SNOW_ROOT` 指向本次恢复目录，为它单独放置匹配的 secrets，使用全新空 WAL 目录、独立 Compose 项目名及隔离端口或另一台主机。先单独启动数据库，核对恢复点后发生的撤权、删除、过期登录、对外调用和账单，恢复这些限制后才能启动写作进程。模型通道保持关闭，直到确认没有重复扣费风险。验证旧版合成账号、章序、历史与下载后切换流量。保留原实例与旧备份，按授权的留存和删除清单另行处置。
