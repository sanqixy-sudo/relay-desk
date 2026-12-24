# Relay Desk 服务器部署

适合一台 VPS、一个机器人和一位管理员。镜像内含网页和 Python 服务，不需要外置数据库。网页和 Telegram 共用 SQLite。不要给同一数据卷启动多个实例，也不要让 Worker、旧版进程和新容器同时接收同一个机器人的更新。

## 一键安装

[按快速安装步骤操作](../README.md#快速安装)。一键脚本优先使用 GitHub Release 中按架构发布的镜像，获取不到清单时在本机构建指定版本，无需登录 GitHub Packages。若已下载完整源码，也可在仓库根目录用 root 执行 `bash install.sh --local`。脚本创建独立的 Compose 目录，源码更新时请先备份，再从目标版本源码构建新的镜像标签，修改部署目录 .env 的 RELAY_IMAGE 后执行 `docker compose up -d --pull never --wait`。

## 升级默认安装

已通过一键脚本安装 v2.2.0 至 v2.2.3 且保留默认路径、端口及 Compose 文件时，在原服务器以 root 执行以下命令。请先确保原服务运行正常。

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.4/install.sh | bash -s -- --upgrade
```

脚本检查部署参数和数据卷，在原数据卷中保存快照并切换镜像。升级期间机器人短暂重启。新容器健康检查通过后才更新 `.env`，未通过会尝试切回旧镜像。完成后刷新网页。请另行保管主密钥备份。

## 在自己的 GitHub 仓库构建镜像

1. 将本次代码合入自己的默认分支。Fork 的 Actions 默认可能停用，在仓库的 Actions 页面启用。运行工作流所需的包写入权限已在发布任务中声明。组织策略仍须允许创建 Packages。
2. 分支提交和拉取请求执行后端测试、前端类型检查与构建、AMD64 及 ARM64 原生容器测试。手动运行也只验收。ARM64 使用 GitHub 托管的 `ubuntu-24.04-arm`，私有仓库需确认该 runner 可用。
3. 验收通过后，在 GitHub Releases 基于已合并的提交创建新的稳定标签，例如 `v2.2.4`。只有推送 `v主版本.次版本.修订号` 才会发布。发布任务使用 `GITHUB_TOKEN` 和 Buildx 推送同名版本与 `latest`。无需在仓库保存机器人密钥。
4. 在 Actions 确认发布成功，打开 Packages 核对镜像及两个架构。GHCR 包可能默认为私有。公开项目可在 Package settings 中将包设为 Public。私有部署应在服务器通过 `docker login ghcr.io` 使用仅有读取权限的凭据。若仓库改名，请在服务器设置 `RELAY_IMAGE=ghcr.io/小写所有者/小写仓库名:v2.2.4`。

## 使用本地构建的 AMD64 镜像

如果手头已有 `relay-desk-v2.2.4-linux-amd64.tar.gz`，将其与 `docker-compose.yml` 放在服务器同一目录。仅适合 Linux x86_64。无需等待首次发布，执行

```bash
docker load -i relay-desk-v2.2.4-linux-amd64.tar.gz
RELAY_IMAGE=relay-desk:v2.2.4 docker compose up -d --wait
docker compose exec relay python store.py setup-code
```

在同目录的 `.env` 保存 `RELAY_IMAGE=relay-desk:v2.2.4`，后续命令会继续使用本地镜像。切换到 GHCR 时再修改该值。服务器上应另外保存数据卷和密钥卷。

## 服务器及面板

安装 Docker Engine 和 Compose v2。为域名配置 DNS 和有效 HTTPS 证书。出站需要访问 api.telegram.org。Turnstile 另需 challenges.cloudflare.com，浏览器需能加载 telegram.org 的 Mini App 脚本。AI 功能需能访问自行配置的模型服务。

把仓库根目录的 [docker-compose.yml](../docker-compose.yml) 复制到服务器的 `/opt/relay-desk` 目录。容器内服务继续使用 8090，宿主机默认监听 `127.0.0.1:13333`。生产环境建议在同目录 `.env` 填入实际发布的镜像版本来固定升级时机，例如

```dotenv
RELAY_IMAGE=ghcr.io/sanqixy-sudo/relay-desk:v2.2.4
RELAY_PORT=13333
```

使用宝塔 Docker 编排或 1Panel 容器编排时也可直接粘贴 Compose 内容。在项目目录运行

```bash
docker compose up -d --wait
docker compose ps
docker compose exec relay python store.py setup-code
```

安装码有效 15 分钟，重新生成会使旧码失效。可以在面板内的容器终端运行 `python store.py setup-code`。首次安装前不要把安装码写进访问链接。账号创建成功后安装入口关闭。

### HTTPS 与反代

在宝塔「网站 → 反向代理」或 1Panel「网站 → 反向代理」中将整个独立域名代理至 `http://127.0.0.1:13333`。保留请求 Host、Origin 和 Cookie，开启 WebSocket，禁用缓存，HTTP 跳转 HTTPS。先用 `docker inspect -f '{{.HostConfig.NetworkMode}}' 容器名称` 检查 OpenResty 的网络模式。host 模式可直接使用宿主机回环地址。桥接模式下，一键部署的项目可用 `docker network connect relay-desk_default 容器名称` 将 OpenResty 加入同一私有 Docker 网络，代理至 `http://relay:8090`。若面板重建 OpenResty 容器，需要重新加入网络或在面板中持久化该设置。不要将管理端口直接暴露到公网。请保留应用对 /verify 与 /mini 设置的 Telegram Web 嵌入规则，避免反代额外加上 X-Frame-Options DENY。原生 Nginx 可在站点的 HTTPS server 块内使用

```nginx
location / {
    proxy_pass http://127.0.0.1:13333;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 3600s;
    client_max_body_size 21m;
    proxy_cache off;
}
```

默认忽略外部转发头，登录记录和每 IP 限速使用直连地址，经过反代可能显示代理 IP。需要真实 IP 时，在反代覆盖而非追加转发头后，将容器启动命令改为 `uvicorn main:app --host 0.0.0.0 --port 8090 --no-access-log --proxy-headers --forwarded-allow-ips=可信代理IP`。只信任实际反代地址。可在反代层为管理接口增加访问控制，保留 /verify、/assets/、/api/v1/verify 的访客访问。管理员通过 Telegram 打开时需允许其访问 /mini 与管理 API。

## 网页初始化

1. 通过自己的 HTTPS 域名打开首页。提供一次性安装码，创建管理员账号，密码长度为 6 至 256 个字符。公网部署建议使用更长的独立密码并启用动态二次验证。
2. 在「机器人设置」填写 BotFather 提供的 Token，点击「校验并连接」。服务先检查 getMe 和现有 Webhook。已设置 Webhook 时先从旧服务解除，避免错误切换。Token 更新限同一个机器人。
3. 用自己的 Telegram 账号私聊该机器人，发送 `/myid`。收到数字 ID 后在网页输入该 ID，点击「发送绑定请求」。在 Telegram 核对短码并确认，回网页点击「已确认，完成绑定」。两分钟内完成。绑定前没有用户中继功能。以后所有人都可以私聊查询自己的 ID。
4. 在「机器人设置」填写当前站点的 HTTPS 地址，不带路径，保存。配置欢迎语、联系方式、快捷回复、每分钟限速和离线回复。离线回复每位联系人每小时至多一次。
5. 在「安全中心」启用验证器并离线保存一次性恢复码。推荐再添加通行密钥。启用动态验证后所有登录方式均需动态码或恢复码。Telegram 登录时只确认本人主动发起且短码一致的请求。会话有效期 7 天，可在设备列表注销。更换域名前先在旧地址移除通行密钥并清空公网地址。

### 查看和复制凭据

在「机器人设置」「广告识别」「人机验证」或「数据备份」中点击眼睛，查看机器人 Token、主备 API Key、Turnstile Secret Key、WebDAV 应用密码或 S3 Secret Access Key。输入框有新内容时会预览当前输入，清空输入框后可重新查看已保存的值。点击「复制」会写入系统剪贴板。30 秒后、切换标签页或离开当前设置页面时自动隐藏，剪贴板内容仍由系统管理。

仅已登录的管理会话可按项读取凭据，日志记录查看时间与类别。已保存的明文不会填入编辑表单。更换 AI 接口或异地备份目标时请重新填写对应凭据。

### Telegram 入口和命令

在「机器人设置」开启 Telegram 管理台后，绑定的管理员私聊发送 `/web`，即可从概览卡片打开管理台、客服会话、联系人、广告复核或设置。服务器会检查 Telegram 签名、五分钟有效期及管理员 ID。首次登录新会话时按账号设置检查动态码，已用过的登录数据不能再创建会话。登录后的管理操作使用当前会话，无需重复输入管理员密码。请在共用设备上及时退出登录。其他人若取得已登录的会话，也能修改密码、添加通行密钥或导出聊天记录。

访客命令为 `/start`、`/myid`、`/help`、`/verify`、`/status`。普通用户仅在 Turnstile 模式下收到验证网页按钮。管理员可使用 `/sessions`（兼容 `/list`）、`/unread`、`/review`、`/whitelist`、`/dashboard`、`/settings` 等命令，完整列表见 `/help`。首次连接时默认只推送 `/myid`。关闭自动推送后仍可手动推送，也可直接在私聊中输入命令。绑定或更改菜单时默认推送完整命令。在「命令管理」检查两组命令预览，点「重新推送命令」，页面显示最近一次回读核对结果。菜单按钮默认显示命令，管理员可单独改为打开管理台。

### 管理员撤回回复

管理员发送消息后，可点简短回执上的「撤回」，也可以在「在线客服」点撤回图标。机器人先删除访客收到的消息，成功后再清理管理员的原回复或网页同步副本和操作卡片。Telegram 拒绝撤回时，按钮仍可重试。若仅管理员端清理失败，界面会单独提示。已撤回内容不会显示在会话列表、Telegram 历史和网页对话中，数据库仍保留原记录和撤回时间。旧版网页回复未记录副本 ID，不能可靠定位的副本需手动删除。

### 测试 Cloudflare Turnstile

1. 在 Cloudflare Turnstile 创建 Managed 组件，将实际站点主机名加入允许列表。通过该 HTTPS 域名打开「人机验证」，选择 Cloudflare Turnstile。
2. 输入本站域名（如 `https://relay.example.com`，不带路径），或点「使用当前域名」。此地址与「机器人设置」共用。填写 Site Key 和 Secret Key。已保存的私钥默认打码，点眼睛可查看，留空表示沿用。
3. 点「测试 CF 验证」并完成页面中的组件验证。此时无需先保存。服务端使用本次填写的私钥向 Cloudflare Siteverify 请求核验，还会核对主机名、操作名和一次性标识。只有全部通过才显示成功。测试不写入访客状态，不会触发机器人消息。演示密钥无法证明生产配置可用。
4. 组件加载失败时检查浏览器拦截规则和网络。域名未授权时检查 Turnstile 允许列表。私钥错误时核对两把密钥是否属于同一组件。服务器连接失败时检查容器访问 `challenges.cloudflare.com` 的能力。
5. 测试通过后直接保存设置。用另一个 Telegram 账号发 `/verify`，通过机器人下发的限时按钮验收 Telegram 身份校验与消息放行。单独打开 `/verify` 不含 Telegram 签名和一次性标识，不能验证身份。

### 验证与广告

默认启用本地随机题。可关闭、指定题型或勾选题库。验证失败默认 2 次锁定 6 小时，可在联系人页解锁。网页验证临时链接和本地题目有效期 2 分钟，过期后重新发送 /start。首条咨询暂存 5 分钟，期间请勿连续发送多条消息。验证完成后首条有效消息自动提交审核。

Turnstile 通过后，机器人自动删除本次验证提示和「打开安全验证」按钮，保留访客原消息与送达回执。切换到备用题时也会移除原按钮。清理失败会在后台最多重试两次，过期链接由后台定期清理。旧版本未记录验证提示的消息 ID，升级前发出的提示无法自动删除。

广告过滤默认关闭。填写公网 HTTPS 的 OpenAI 兼容基础地址（通常以 /v1 结尾）、密钥、模型后建议选轻度。主接口与备用接口各自手动填写地址、API Key 和模型 ID，可单独测试。启用备用后，主接口超时或格式异常会改用备用模型。均失败时可选放行、转人工或延迟重试，重试耗尽转人工。审核开启且模型已配置时，自动提交文字、Telegram 照片及说明给所选接口，不需要勾选多模态。照片缩放至最长边 1280 像素并转为 JPEG。单张源文件上限 8 MiB、1600 万像素。图片文字、二维码推广由模型判断，不会自动打开二维码。视频、文档等只处理文字说明。开启合并等待后还会附带同一访客近一分钟最多五条已送达来信摘要，每条最多 160 字。请在欢迎语中告知访客数据用途。系统规则参考了 [tg-spam 的结构化判定思路](https://github.com/umputun/tg-spam/blob/master/lib/tgspam/openai.go)，中文提示词和分档策略可自定义。服务要求模型返回 score、category、reason 的 JSON 对象。

| 级别 | 隔离条件 |
| --- | --- |
| 无 | 跳过关键词和 AI |
| 轻 | 风险分 ≥ 95 |
| 中 | 风险分 ≥ 80 |
| 高 | 风险分 ≥ 60 |

轻度模式对完整匹配的“你还买吗”“还收吗”“300 元包邮”等短句直接放行，追加网址、推广等内容仍会送审。手动关键词优先于短句保护。风险分是模型估计。应先测试「你还买吗」「300 元包邮」「上次你问的有货了」与明显引流样本。广告白名单仅跳过广告检测，验证豁免单独设置。非关闭模式下，手动设置的关键词命中会直接隔离。接口超时或格式异常默认放行，在仪表盘显示告警。被隔离的访客收到提示，管理员在「隔离与重试」处理。标记误判会放行并计入统计，不会自动训练外部模型。收到 👌 表示机器人成功发给管理员，不能证明对方已阅读。Telegram 不支持回应时使用文字回执。中断时 Telegram 可能已经接收消息，人工重试前请检查目标会话。

在「消息与回执」可以更改审核提示、自动删除、回执和隔离通知。仅实际调用模型时显示审核进度。文字和媒体都成功转交后，默认添加 👌，也可选择引用回复 ✅。拦截时默认添加 🤔，引用消息显示「❗️疑似广告」。Telegram 的标准回应列表不支持单独的 ❗️。管理员可点隔离项的「详情」查看近期对话与复核记录，选择放行、误判并放行、白名单放行、删除或屏蔽。放行投递成功后会尝试清除拦截通知和原表情。投递失败可在会话或隔离列表重试。

### 分条广告、前文回撤与误判

广告识别默认关闭。启用轻、中或高档后，下列设置位于「防骚扰策略」。

- **合并等待**默认 3 秒，每次新来信会延长等待，第一条最多等 12 秒。一次最多合并同一访客的 8 条消息、1 张照片，合计约 3800 字。等待设为 0 可关闭合并和近期上下文。多个联系人默认可以同时处理 3 个会话，单一会话的待投递消息按顺序处理。
- **分条引流识别**关注推销、卖点和引流账号或试用入口的组合。例如先说网络卡顿，再介绍 VPN、宣传匿名加密、附带防失联账号。纯粹询问 VPN 和举报广告不会仅因包含这些词被该组合规则拦截。短句、不同说法和图片仍可能误判，建议先用测试号验收。隐藏链接只提取主机名，不访问链接。重复广告开关会比对已隔离文本与 Telegram 图片标识的指纹，人工标记误判会清除此指纹。
- **命中广告后回撤前文**默认开启。隔离的广告达到 95 分时，尝试从管理员私聊删除该访客最近 60 秒内已投递的最多 5 条自动转发，包括通知卡片、媒体和长消息副本。回看上限 300 秒、10 条，分数阈值可调。以服务接收时间为准，管理员最后一次回复前的消息、人工放行、白名单、其他用户或旧管理员的消息都不回撤。该功能依赖 2.2 开始记录的投递 ID，无法补撤升级前的消息。
- **复核**会按原顺序显示整组内容和实际回撤结果。Telegram 可能拒绝删除，已读内容和系统通知也无法收回。确认误判可整组放行，已成功撤掉的部分会重新投递。点击删除或屏蔽也作用于整组。启用回撤时，已送达消息的 Telegram 原始数据会暂存约 6 至 7 分钟，正常聊天记录另按历史保留策略管理。
- **防刷屏**支持 5 秒突发限制、每分钟媒体、文本重复和总量限制，以及超限重新验证。自动处罚默认为关，可选连续命中后禁言或屏蔽。黑白名单页可批量管理并解除禁言。管理员回复后自动加入白名单为独立选项，默认关闭。
- **智能验证**可按过去 30 天内收到有效消息的活跃天数延长间隔。单独设置的验证间隔和永久豁免优先。CF 故障备用题默认关闭。开启后服务器确认服务故障才会在 Telegram 内发计算题，答错验证不会自动降级。

### 管理工具与服务诊断

在「群发通知」开启功能并保存后，输入正文生成收件人预览，核对内容和人数后点击「确认群发」。Telegram 也可发送 `/broadcast 通知内容`，随后点击确认。预览两分钟有效，发送前会再次排除已屏蔽用户。`/cancel` 取消选中会话和未完成群发，已在发送中的单条消息可能仍会送达。请只向同意接收通知的联系人群发。

- `/ping` 检测 Telegram 与已配置模型的延迟，`/stats` 显示今日统计。「数据统计」可切换今天、7 天和 30 天。模型单价按每百万 Token 设置，主备请使用相同币种。缺失 Token 数据的调用不计费用。
- `/export 用户ID` 向绑定管理员发送对应会话的 JSON Lines 文本记录，最多 15 MiB。网页「数据备份」可直接下载全部聊天记录。`/backup` 在服务器生成快照。
- 「服务检测」检查数据库、Telegram、主备模型、域名 HTTPS 和 CF 服务端。模型测试可能产生费用。完整 CF 验证仍需在「人机验证」点击测试按钮。登录失败及服务故障提醒合并发送，同类提醒间隔 10 分钟。Telegram 不可用期间无法实时送出提醒，恢复后补发。
- 「版本更新」检查本仓库 GitHub Releases 的最新稳定版，可启用每日检查。检查不会自动拉取或替换运行中的镜像。

### 加密异地备份

在「数据备份」填写 WebDAV 已存在的目录 URL、用户名和应用密码，或 S3 兼容存储的桶目录 HTTPS URL、区域、Access Key ID 与 Secret Access Key。地址必须为可直连的公网 HTTPS 端点，不支持跳转和带签名的查询参数。请授予指定目录的最小写入权限，远端保留周期由存储服务配置。保存后手动下载一次数据库，检查上传状态。

每日和手动快照上传前使用本机 master.key 加密，文件以 `.sqlite.fernet` 结尾。上传限 128 MiB，超限或失败仍保留本地快照。原始聊天和本地下载的数据库仍含明文数据。请将 master.key 与备份分开保管。恢复时先在持有原密钥的容器中解密到新文件，再按下方手工恢复流程处理。

```bash
docker compose cp ./backup.sqlite.fernet relay:/tmp/backup.fernet
docker compose exec relay python store.py decrypt /tmp/backup.fernet /tmp/restored.sqlite
docker compose cp relay:/tmp/restored.sqlite ./relay.sqlite
```

确保导入的远端文件对容器 UID 10001 可读。快照不恢复群发任务、临时验证、回滚请求和登录会话。

### 可选的宿主机回滚助手

应用容器不挂载 Docker 套接字。要启用网页回滚，需先在宿主机将已验证的 2.1.0 镜像加载到本地。在仅包含原始 docker-compose.yml、没有其他 override 文件的项目目录，使用有 Docker 权限的受信任账号运行仓库内的脚本。使用相同的项目名与 .env。可由系统服务守护。

```bash
python3 ops/host.py --previous relay-desk:2.1.0
```

助手每 30 秒检查一次容器健康状态，恢复后可触发补发提醒。网页只能请求回滚至启动助手时指定的本地镜像。确认回滚目标后，助手停机、保存 before-restore.sqlite、移除新版专用配置、退出所有登录并取消未完成的群发，然后写入 docker-compose.override.yml 固定旧镜像 ID。成功后助手退出。回滚只支持 2.2 到 2.1.0。切换回 2.2 时要移走助手生成的 override 文件，重新检查新版设置。操作前请额外保留数据库和密钥离线副本。容器持续停机期间应依靠独立监控。

## 备份、恢复和升级

从 Relay Desk 2.0 或 2.1 升级至 2.2 时保留原 Compose 项目和两个卷。启动时自动升级数据库并将原有隔离项纳入复核记录。离线镜像升级时先用 `docker load` 导入新版本，修改 `RELAY_IMAGE` 后直接 `docker compose up -d --wait`，无需执行 pull 或重新初始化账号。

Compose 使用两个命名卷。保持项目目录或项目名称固定，避免意外使用空卷。数据卷保存 SQLite 和最近七份日常快照。密钥卷保存 master.key，丢失后无法解密配置。数据库中的聊天内容没有加密，主机应启用磁盘保护。备份时把两者存放到不同的安全位置。不要提交备份、日志或密钥。不要执行会删除持久卷的清理命令。

- 「数据备份」可以下载数据库，或者选择服务器已有快照安排恢复。确认后在面板重启容器。恢复前自动保存 `/app/data/backups/before-restore.sqlite`。恢复会覆盖登录设置和消息，注销所有会话，未投递项目留待人工复核。历史清理不影响现有快照。
- 忘记密码或丢失二验时，在服务器终端运行 `docker compose exec relay python store.py recover`，交互设置新密码，重置通行密钥和二验，然后重新登录。机器人绑定仍保留。
- 更新前下载备份并保管密钥。修改 `RELAY_IMAGE` 到目标版本后运行 `docker compose pull && docker compose up -d --wait`。回滚时改回旧标签并使用同版本的数据库备份。

手动备份密钥到受保护的目录，建议转存到离线保管处

```bash
umask 077
docker compose exec -T relay python store.py backup
docker compose cp relay:/app/secrets/master.key ./master.key
chmod 600 ./master.key
```

手工恢复仅使用自己的可信快照。在原有密钥卷可用的情况下，把备份命名为 relay.sqlite，在项目目录运行

```bash
docker compose stop relay
docker compose run --rm -T relay python store.py backup
docker compose run --rm -T -v "$PWD/relay.sqlite:/tmp/restore.sqlite:ro" relay python store.py restore /tmp/restore.sqlite
docker compose up -d --wait
```

确保挂载的备份对容器 UID 10001 可读。换机时还需先将原 master.key 恢复到新密钥卷的 /app/secrets/master.key，属主为 10001:10001，权限 0600。不要使用新生成的主密钥解密旧备份。

## 开发与验收

使用 Node 24、Python 3.12 和单进程 Uvicorn。仓库根目录执行

```bash
python3 -m venv server/.venv
server/.venv/bin/python -m pip install -r server/requirements.lock
server/.venv/bin/python -m unittest discover -s server -v
(cd web && npm ci && npm run build)
docker build -t relay-desk:v2.2.4 .
RELAY_IMAGE=relay-desk:v2.2.4 docker compose up -d --wait
```

直接运行可在 server 目录执行 `.venv/bin/python -m uvicorn main:app --port 8090`，另开终端在同一目录运行 `.venv/bin/python store.py setup-code`。前端构建结果由 FastAPI 托管。GET /health 验证服务和数据库，机器人联网状态以后台为准。

验收时使用独立测试机器人和第二个 Telegram 账号。测试私聊首条自动转发、文字与带说明的图片、网页回复和撤回、Telegram 引用回复、广告隔离后放行、Turnstile 验证、容器重启和数据恢复。不要用真实客户聊天做联调。发布完成后用 `docker buildx imagetools inspect 镜像名:版本` 查看架构。
