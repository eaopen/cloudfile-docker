# CloudFile Compose 部署

> **用途**：本仓的 Compose 部署入口说明（自包含）。
> **适用版本**：CloudFile `14.0.0-cf.0`，基于 Seafile CE 14。
> **状态**：当前有效。

本目录是部署实现本体：`docker-compose.yml`、可选 profile 覆盖文件、`Caddyfile` 与
`.env.example`。产品与规划文档不在本仓维护。

## 快速开始

```bash
cd deploy/compose
cp .env.example .env          # 修改主机名、管理员邮箱/密码、两个数据库密码
docker compose config --quiet # 检查解析后的配置
docker compose up -d
docker compose logs -f cloudfile
```

首次启动会初始化数据库、Seafile 配置和管理员账号；`INIT_SEAFILE_ADMIN_*` 只在首次初始化时使用。

## 多实例共享 SSO（可选）

同一安全域的多个独立 CloudFile 实例可共用一个 Authentik Application/OAuth Provider（Client ID、Secret、端点与身份声明），不要求每实例新建 Provider。DEV/PROD、不同客户或不同安全策略仍分别配置。每实例保留自己的 canonical 外部地址、数据库、Session/CSRF、权限和服务凭据。

1. 在已有 CloudFile OAuth Provider 中登记每个实例**准确的**回调 URI（Strict），例如 `https://cf1.example.com/oauth/callback/`、`https://cf2.example.com/oauth/callback/`。若实际 canonical 有 SITE_ROOT 前缀则包含该前缀。不要使用任意通配回调；不更改现有 Provider 名称、subject 模式或账号绑定。启动器根据当前实例的 protocol、hostname 和 SITE_ROOT 生成回调，无需另配回调变量。
2. 在受控部署目录创建一份公共 `.env.sso`（权限 0600，禁止提交）。新部署可从本目录 `.env.example` 中提取 `CF_ENABLE_SSO`、`CF_SSO_OAUTH_*`、`CF_SSO_EAP_OIDC_*` 变量，按真实 IdP 填写并启用 SSO；现有部署保留原来已验收的值。例子：

   ```bash
   (umask 077; set -C; grep -E '^(CF_ENABLE_SSO|CF_SSO_OAUTH_[A-Z_]+|CF_SSO_EAP_OIDC_[A-Z_]+)=' .env.example > .env.sso)
   ```

   EAP 场景保留可信 userId/工号映射及 Issuer/JWKS 配置。组织目录地址可按相同方式维护，但机器认证 secret/key-id、管理员及 Federation 凭据不随 OAuth Client 自动共享，按现有信任边界配置。
3. 每实例的 `.env` 仅保存本实例配置；删除已继承的重复 SSO 键（包括空值或 `CF_ENABLE_SSO=false`），仅保留有意覆盖的项。使用不同 Compose project 名称、数据目录、独立的密钥、端口或反向代理入口；原生网页优先不同主机名，避免同域根路径 Cookie 相互覆盖。不能只改端口来隔离 Cookie。EAP 的服务端会话与原生短期文件票据继续按实例使用。
4. 在各自实例的部署目录执行，公共文件路径按现场调整：

   ```bash
   docker compose --env-file /secure/cloudfile/.env.sso --env-file .env config --quiet
   docker compose --env-file /secure/cloudfile/.env.sso --env-file .env up -d
   ```

   Compose 按顺序读取文件，后者覆盖前者；shell 中同名变量优先，发布时避免意外覆盖。后续 config/up/重建均使用同样的 env-file 参数。不要输出完整解析配置（含密钥）。单实例原有 `docker compose up -d` 不变。
5. DEV 双实例验收：验证真实 OAuth 首次登录/建号、交替及并发访问、回调 state 与错误回调拒绝、账号 UID/权限、Cookie 隔离、上传下载、实例离线、注销/撤权及密钥轮换。共享 Client 不代表共享 Session 或跨实例即时注销。共享 Secret 泄漏影响同组实例；有独立安全边界时使用独立 Client，轮换时协调同组实例。不要为此新增认证网关或共享 Session 数据库。

参见 [Compose 多环境文件](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/) 与 [Authentik OAuth2/OIDC Provider](https://docs.goauthentik.io/add-secure-apps/providers/oauth2/)。

## 组件边界

- **复用 Seafile CE**：资料库、同步、WebDAV、分享、预览，以及 CE 已有的 LDAP/SAML/角色/2FA。
- **CloudFile 新增**：目录 ACL、组织映射、审计、可替换检索、多存储、外部资料源、文件操作生命周期。功能默认值以当前 `.env.example` 和启动生成器为准；普通库 Checkout 默认 OFF，其他内置能力按实际支持开启。
- **外部组件**：MariaDB、Redis、Caddy、SeaSearch、Meilisearch、Metadata Server、seafile-ai、OnlyOffice、SeaDoc、MinIO 均为独立容器，许可与升级策略单独评估。

## 上线前必读

- 开启 `CF_ENABLE_DIR_ACL=true` 时，不得对外暴露**未应用** `patches/seafdav/*` 的 WebDAV 入口；只在前端隐藏入口不够，改过的客户端可以直连端口。
- 桌面同步/SeaDrive 不受影响：Server 侧对同步与打包下载做 fail-closed 整库/整树预检。
- WebDAV 读侧回归断言见 `tests/e2e/full/acl_matrix.py`；全部通过 = 补丁随镜像生效。
- 变量清单与逐项说明见本目录 `.env.example`（带注释，是唯一变量权威）。

## 构建与镜像

镜像与发行包由 `build/cloudfile_14.0/build-in-docker.sh` + `image/cloudfile_14.0/docker-build.sh`
生成，来源 SHA 由根目录 `release.yaml` 解析后写入 `build-receipt.json`。
入口说明见根目录 `README.md`、`CLOUDFILE.md`、`AGENTS.md`。


## 库级 Checkout（OFF / OPTIONAL）

普通文件库默认 **OFF**，只使用 Seafile 原生版本与权限能力，不进入 Guard SQL；
专业库可显式设为 **OPTIONAL**，允许用户对单个文件主动 Checkout、Commit、
Checkin。本产品**不提供 REQUIRED**（强制全部签出）模式。

`CF_ENABLE_CHECKOUT=false` 是全局总开关（默认）；开启总开关后，
仍然**只**对 `CF_CHECKOUT_REPOS` 中列出的 **Repo UUID** 启用 OPTIONAL：

```env
CF_ENABLE_CHECKOUT=true
CF_CHECKOUT_REPOS=11111111-1111-4111-8111-111111111111
```

`CF_CHECKOUT_REPOS` 为空则所有库保持 OFF。每个 UUID 必须是标准小写形式，
多库用逗号隔开。配置启动时校验并同步生成 Hub 与原生 `seafile.conf`
（Go/C 使用 `checkout_repo_ids`）；变更需协调重启对应服务。
无新表、库级运行时数据库查询、文件类型自动切换或动态策略后台。

**运维变更纪律：** 将 OPTIONAL 库移出列表或关闭总开关之前，先停止新签出，
完成/取消该库所有活动 Checkout、处理 Agent 本地待确认任务，并确认不存在
未过期的 Guard 租约。不能通过关闭能力绕过尚未完成的独占编辑。
原先全局启用 Checkout 的部署升级时，必须先将仍有活动锁的库
纳入白名单，并在统一重启前完成核对。

仅 OPTIONAL 库依赖 Guard 表；Guard 失效时对应库拒绝不安全写入，
但未启用的库继续普通文件操作。与 Hub PR #50、
Agent2 #10 / #1 联动验收后再向 PROD 发布。
