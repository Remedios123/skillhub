# SkillHub 在 MCP 网关服务器上的部署指南

本包固定到讯飞 SkillHub `v0.2.28`，上游提交 `b81af32f145c393c03051865031eae7bfbeaafa4`，Geehy 发布号 `v0.2.28-geehy.1`。服务器使用 Linux amd64、已有 Docker Compose 和 `/data` 挂载点。员工入口为 `https://mcpgateway.geehy.com/skillhub/`。

## 1. 上传和初始化

在网关服务器上用普通部署账号执行以下命令。需要持有 sudo 权限。

```bash
sudo install -d -m 0750 -o "$(id -u)" -g "$(id -g)" /data/skillhub
mkdir -p /data/skillhub/incoming
```

用堡垒机将 `skillhub-v0.2.28-geehy.1-linux-amd64.zip`、`install-skillhub.sh`、`SHA256SUMS` 和本指南上传到 `/data/skillhub/incoming/`。

```bash
cd /data/skillhub/incoming
sha256sum -c SHA256SUMS
bash install-skillhub.sh
```

安装器创建版本目录并初始化 `config/site.env` 和 `config/secrets.env`。已有配置或密钥会保留。版本目录已存在但压缩包校验值不同的时候，安装器会停止。部署包外的密钥及业务数据保存在 `/data/skillhub`。数据库、Redis 和技能文件分别位于 `data/postgres`、`data/redis`、`data/skills`。

## 2. 在现有 Keycloak 登记 SkillHub

使用现网管理员账号进入 Keycloak Admin Console，选择现有 `mcp-gateway` realm。

1. 在 **Clients → Create client** 创建 OpenID Connect 客户端，Client ID 填 `skillhub`。
2. 开启 **Client authentication** 和 **Standard flow**。关闭 Direct access grants、Implicit flow 和 Service accounts roles。
3. **Root URL** 和 **Home URL** 填 `https://mcpgateway.geehy.com/skillhub/`。**Valid redirect URIs** 只登记 `https://mcpgateway.geehy.com/skillhub/login/oauth2/code/keycloak`。**Web origins** 填 `https://mcpgateway.geehy.com`。保存后在 **Credentials** 获取这个客户端的密钥。
4. 复用 realm 现有的 CAS 身份提供方。若 Keycloak 登录页显示身份提供方列表，员工选择现有 CAS 入口。首次验收使用一个无邮箱工号。SkillHub 用 Keycloak 的 OIDC `sub` 绑定身份，登录名优先来自 `preferred_username`。这套部署沿用现有工号登录名和 `profile` client scope。
5. 在服务器上运行以下命令，将 `SKILLHUB_OIDC_CLIENT_SECRET` 替换为新客户端密钥，保持文件权限 `0600`。

```bash
editor /data/skillhub/config/secrets.env
chmod 600 /data/skillhub/config/secrets.env
```

保留服务器本地生成的 `skillhub-admin` 引导管理员口令。从 `secrets.env` 在服务器上查阅，用该账号完成首位企业管理员的授权。已有企业管理员且已验证可独立使用后，可在 SkillHub 系统认证设置中关闭本地密码登录，并将 `site.env` 的 `BOOTSTRAP_ADMIN_ENABLED` 改成 `false`，供后续重启使用。浏览器回调使用现有 HTTPS 证书。若发现请求的证书在容器内不受信任，先确认企业 CA 信任和域名解析，再重试预检。

## 3. 准备镜像

```bash
cd /data/skillhub/releases/v0.2.28-geehy.1
bash deploy/enterprise/linux/deploy.sh pull-images
```

SkillHub 应用和扫描服务使用讯飞的阿里云镜像，PostgreSQL 与 Redis 使用 ECR Public。部署脚本核对五个镜像的架构，记录来源、摘要、镜像 ID 和可用的 OCI revision。

若需要离线部署，在有 Docker 和外网的 Linux amd64 或 WSL 构建机先解压同一 ZIP 到一个目录，从解压目录运行以下命令。

```bash
export SKILLHUB_IMAGE_WORKSPACE="$PWD/images/v0.2.28-geehy.1"
bash deploy/enterprise/linux/deploy.sh pull-images --official
bash deploy/enterprise/linux/deploy.sh export-images
```

将构建机镜像目录里的 `images.tar.gz`、`images.env`、`images.jsonl`、`SHA256SUMS` 一起上传到目标服务器的 `/data/skillhub/images/v0.2.28-geehy.1/`。目标机从版本目录运行：

```bash
bash deploy/enterprise/linux/deploy.sh load-images /data/skillhub/images/v0.2.28-geehy.1
```

## 4. 检查、启动和验收

```bash
cd /data/skillhub/releases/v0.2.28-geehy.1
bash deploy/enterprise/linux/deploy.sh check
bash deploy/enterprise/linux/deploy.sh up
bash deploy/enterprise/linux/deploy.sh status
bash deploy/enterprise/linux/deploy.sh logs server
```

`check` 验证解析后的 Compose 配置、镜像锁、宿主机和容器内的 Keycloak discovery。`up` 等服务健康后才安装 Nginx 路由，并在检查子路径首页、静态资源、认证 API 和 OAuth 回调后更新 `current`。它还会比较热重载前后的网关首页和匿名 MCP HTTP 响应。自动检查失败时命令返回非零，具体原因从输出和服务日志确认。

员工端实际验收：

- 用一个无邮箱工号打开 `https://mcpgateway.geehy.com/skillhub/`，完成 CAS 登录、SkillHub 退出和再次登录。核对所有跳转都回到 `/skillhub/` 下。
- 用部门试点空间上传测试包，选择「仅命名空间」，完成扫描、管理员批准和成员下载。对部门外工号分别验证搜索和直达下载都无法取得该包。
- 从现有网关客户端再次验证正式 CAS 登录及 MCP 调用。把自动检查与真人联调结果分别记录。

首轮验收包括 SkillHub 的登录和技能发布。DeerFlow 会话中的自动发现和加载需要后续适配。

### DeerFlow 员工令牌联调

此配置默认关闭，需要包含员工令牌认证代码的 SkillHub 服务端构建。原发布号沿用 `v0.2.28-geehy.1`。用 `install-deerflow-server.py` 备份现有部署文件并切换服务端镜像，保留其余镜像记录。

在独立联调环境中，让 SkillHub 和 DeerFlow 使用同一个 HTTPS Keycloak realm。为 DeerFlow 的 OIDC 客户端添加专用 Audience 映射，例如 `skillhub-deerflow`，只加入访问令牌。对该客户端关闭 Service accounts、Direct access grants 和 Implicit flow。SkillHub 复用 `SKILLHUB_KEYCLOAK_ISSUER`，从同一 realm 的 `/protocol/openid-connect/certs` 读取 RS256 签名公钥。

在联调环境的 `site.env` 中设置以下变量。`SKILLHUB_ENTERPRISE_BEARER_AUTHORIZED_PARTY` 填写 DeerFlow 的实际客户端 ID，`SKILLHUB_ENTERPRISE_BEARER_AUDIENCE` 填写 Audience 映射值。

```dotenv
SKILLHUB_ENTERPRISE_BEARER_ENABLED=true
SKILLHUB_ENTERPRISE_BEARER_AUDIENCE=skillhub-deerflow
SKILLHUB_ENTERPRISE_BEARER_AUTHORIZED_PARTY=deerflow
```

仅以下 GET 请求接受员工 bearer，路径相对于 SkillHub 子路径 `/skillhub`。

- `/api/web/skills`
- `/api/v1/skills/{namespace}/{slug}`
- `/api/v1/skills/{namespace}/{slug}/resolve`
- `/api/v1/skills/{namespace}/{slug}/versions/{version}`
- `/api/v1/skills/{namespace}/{slug}/versions/{version}/download`

员工先使用企业 SSO 登录 SkillHub，建立现有 Keycloak `sub` 绑定。API 读取已绑定且状态为 `ACTIVE` 的账号，并使用 SkillHub 的角色和技能可见性规则。未绑定、待审核和停用账号返回 HTTP 403，顶层 `errorCode` 分别为 `skillhub.enterprise.account.required`、`skillhub.enterprise.account.pending` 和 `skillhub.enterprise.account.blocked`。无效令牌返回 HTTP 401。现有 SkillHub API 令牌和浏览器登录继续使用各自的认证流程。

本地回归使用合成签名令牌。联调环境需要用实际 Keycloak 客户端和两个试点员工验证成功流程、命名空间成员和非成员的搜索及下载结果，以及未绑定、待审批和停用账号的响应。另需验证 ID token、过期令牌、错误 `aud` 或 `azp`、非白名单路由和写请求被拒绝，并通过实际反向代理验证 `/skillhub` 子路径。记录配置和响应状态，勿记录原始令牌。

## 5. 网关升级、故障处理和撤回

网关切换到新的发布目录后，从 SkillHub 当前版本重新应用路由。脚本定位运行中的 Registry 容器和它实际挂载的 `/etc/nginx/cas-browser.inc`，校验配置并热重载。

```bash
cd /data/skillhub/current
bash deploy/enterprise/linux/deploy.sh route apply
```

首次上线撤回时先移除 SkillHub 路由，再停止 SkillHub 服务。若首次启动尚未创建 `current`，进入 `/data/skillhub/releases/v0.2.28-geehy.1` 执行同样命令。

```bash
bash deploy/enterprise/linux/deploy.sh route remove
bash deploy/enterprise/linux/deploy.sh stop
```

路由脚本保留 `/data/skillhub/backups/` 中的 Nginx 改动前配置。配置校验、重载或公开入口验收失败时，自动恢复修改前的内容。撤回后保留 Keycloak 客户端、私有配置和持久数据。后续版本涉及 Flyway 迁移时，升级前单独备份 PostgreSQL 和技能存储，结合迁移兼容性决定数据库恢复方式。

上游参考：[发行版](https://github.com/iflytek/skillhub/releases/tag/v0.2.28) · [子路径与 OIDC 部署说明](https://github.com/iflytek/skillhub/blob/v0.2.28/docs/09-deployment.md)。
