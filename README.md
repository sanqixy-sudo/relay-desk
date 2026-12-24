<div align="center">

# Relay Desk

自托管的 Telegram 双向客服工作台

在 Telegram 或浏览器回复私信，集中处理验证、广告隔离和误判。

[![Version](https://img.shields.io/badge/Relay_Desk-v2.2.2-18181b)](https://github.com/sanqixy-sudo/relay-desk/releases/tag/v2.2.2)
[![License](https://img.shields.io/badge/license-MIT-15803d)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-Compose_v2-2563eb?logo=docker&logoColor=white)](docker-compose.yml)
[![UI](https://img.shields.io/badge/shadcn%2Fvue-Vue_3-18181b?logo=shadcnui)](web/components.json)

[快速安装](#快速安装) · [配置指南](docs/DOCKER.md) · [手机预览](docs/images/mobile.png) · [更新日志](CHANGELOG.md) · [English](README_EN.md)

</div>

![Relay Desk 在线客服，示例对话使用模拟数据](docs/images/inbox.png)

适合一位管理员管理一个机器人。访客在 Telegram 里发消息，管理员可以引用回复，也可以发 `/web` 打开管理台。访客只在启用 Cloudflare Turnstile 后使用网页验证身份。

## 快速安装

在已安装 Docker Engine、Compose v2、Bash、curl 和 tar 的 Linux 服务器上，以 root 运行以下命令。首次构建需要访问 GitHub、Docker Hub、npm 和 PyPI。

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.2/install.sh | bash
```

[查看脚本](install.sh) · 脚本下载指定版本的源码，优先下载并校验 AMD64 或 ARM64 发布镜像，暂时取不到清单时从源码构建。部署目录为 `/opt/relay-desk`，仅监听 `127.0.0.1:13333`。已有同名项目、目录或数据卷时停止，不覆盖旧数据。

1. **设置反代**。将独立 HTTPS 域名代理至 `http://127.0.0.1:13333`，开启 WebSocket，关闭缓存。若 1Panel 的 OpenResty 使用桥接网络，请查看[容器反代配置](docs/DOCKER.md#https-与反代)。
2. **创建账号**。打开域名，用终端显示的一次性安装码创建管理员账号。安装码有效 15 分钟，切勿公开。
3. **绑定机器人**。在「机器人设置」填写 Bot Token。点击「校验并连接」，私聊机器人发送 `/myid`，将数字填入「管理员 Telegram ID」。点击「发送绑定请求」，在 Telegram 点「本人确认」，再回网页点「已确认，完成绑定」。保存本站 HTTPS 地址。
4. **验证收发**。用另一个 Telegram 账号发送一条私信，完成验证后在工作台回复。在「命令管理」可重新推送命令。开启 Telegram 管理台后，管理员可以使用 `/web`。

安装码过期后可重新生成。创建管理员账号后，安装入口自动关闭。

```bash
cd /opt/relay-desk && docker compose exec relay python store.py setup-code
```

## 从 v2.2.0 或 v2.2.1 升级

如使用默认一键安装，请在原服务器以 root 执行。升级前自动保存数据库快照，保留账号、设置、数据卷和端口。完成后刷新网页。

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.2/install.sh | bash -s -- --upgrade
```

管理员密码至少需要 6 个字符。登录后可直接修改设置、管理账号和导出数据，请保护登录会话，在共用设备上及时退出。

## 日常使用

| 场景 | 操作 |
| --- | --- |
| 处理私信 | 点击 TG ID 复制数字，点击 @用户名 直达 Telegram。支持置顶、附件和快捷回复。👌 表示已转交管理员。 |
| 验证新访客 | 选本地题库或 Turnstile。在网页填入域名、Site Key 和 Secret Key，点击「测试 CF 验证」。 |
| 识别图文广告 | 选择无、轻、中或高。主备 OpenAI 兼容接口各自填写地址、密钥和模型 ID，自动处理照片及说明。 |
| 处理分条引流 | 合并同一访客短时间内的消息。若后续广告达到阈值，尝试撤回已转给管理员的前文。 |
| 纠正误判 | 在「隔离与重试」查看整组消息、判定原因和撤回结果，按原顺序放行或添加白名单。 |
| 查看已保存的凭据 | 点击输入框旁的眼睛，查看并复制机器人 Token、主备 AI 密钥、CF 私钥或备份凭据。30 秒后自动隐藏。 |
| 保护管理账号 | 配置动态验证码和通行密钥，管理已登录设备。数据库和密钥请分开备份。 |

**隐私和限制**　AI 审核默认关闭。启用后，选定的服务商会收到待审文本、图片及相关上下文。请先告知访客。Telegram 可能拒绝撤回，已读内容和通知无法收回。[查看判定阈值、回撤范围和误判处理](docs/DOCKER.md#分条广告前文回撤与误判)。

## 维护

```bash
cd /opt/relay-desk
docker compose ps
docker compose logs --tail 50 relay
curl -fsS http://127.0.0.1:13333/health
```

数据保存在 Docker 命名卷中。请避免执行 `docker compose down -v`。同一个 Bot Token 只运行一个实例。[备份与恢复、反向代理、开发测试](docs/DOCKER.md)

## 技术和许可

Python · FastAPI · SQLite · Vue 3 · TypeScript · [shadcn/ui](https://github.com/shadcn-ui/ui) · [shadcn-vue](https://github.com/unovue/shadcn-vue)

Relay Desk 基于 [17sho/telegram-support-relay-bot](https://github.com/17sho/telegram-support-relay-bot) 的 Python 中继逻辑独立开发，遵循 [MIT 许可证](LICENSE)。详见[项目署名](NOTICE.md)。

`telegram-bot` · `telegram-mini-app` · `customer-support` · `self-hosted` · `anti-spam` · `cloudflare-turnstile` · `docker-compose` · `shadcn-vue`
