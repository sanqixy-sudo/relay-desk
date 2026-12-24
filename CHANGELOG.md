# 更新日志

## v2.2.3

- Cloudflare 人机验证通过后，自动删除 Telegram 里的验证提示和「打开安全验证」按钮。访客原消息和送达后的 👌 回执保留。
- 切换到本地备用题时移除原 CF 提示。仍有效的验证失败后可继续尝试，过期或已替换的按钮由后台清理。
- 删除失败不影响首条消息放行，后台最多再试两次。升级前已经发出的 CF 提示没有记录消息 ID，需要手动删除。

默认一键安装的 v2.2.0 至 v2.2.2 可直接升级。以 root 在原服务器运行以下命令。

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.3/install.sh | bash -s -- --upgrade
```

## v2.2.2

- 机器人可选设置、两组命令预览、联系人复核记录和最近操作默认展开。日志详情支持换行，停用时也能核对已配置的备用接口与 Cloudflare 设置。
- 机器人 Token、主备 API Key、Turnstile Secret Key 和异地备份凭据默认打码。登录管理台后点击眼睛查看，点击「复制」即可使用。30 秒后或离开页面时重新隐藏。
- 每次只读取指定凭据，查看不会把密钥写入编辑框。运行日志只记录查看时间和凭据类别。已登录的管理员会话有权查看凭据，请在共用设备上退出登录。

默认安装的 v2.2.0 和 v2.2.1 均可直接升级。在原服务器上以 root 运行，完成后刷新页面。

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.2/install.sh | bash -s -- --upgrade
```

升级前会保存数据库快照。默认目录为 `/opt/relay-desk`，端口为 `13333`。

## v2.2.1

- 连接机器人后即可推送 `/myid`。在「机器人设置」点机器人链接获取数字 ID，绑定前只提供 ID 查询。绑定成功后可推送完整菜单。
- 「本站域名」支持一键填入当前 HTTPS 地址。欢迎语、联系方式、快捷回复和离线回复改为可选折叠项，附使用说明。
- 管理员密码最低 6 个字符，已有密码继续有效。登录后操作无需重复输入密码。请保护好已登录的设备，共用设备用完请退出。
- 新增一键升级。对默认安装的 v2.2.0，脚本在升级前保存数据库快照，保留账号、设置和数据卷。如果新容器未通过健康检查，将尝试切回旧镜像。

在原服务器上以 root 运行，完成后刷新管理台。

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.1/install.sh | bash -s -- --upgrade
```

此命令适用于默认目录 `/opt/relay-desk` 和端口 `13333`。自定义部署请参考[部署指南](https://github.com/sanqixy-sudo/relay-desk/blob/v2.2.1/docs/DOCKER.md)。

## v2.2.0

Relay Desk 首个独立仓库版本。

- 通过 GitHub 下载固定版本，自动校验并载入 Docker 镜像或从源码构建，一次性安装码初始化管理台。
- 采用 shadcn-vue 的 New York 组件，支持折叠导航、手机端会话、明暗主题和 Telegram Mini App。
- 在后台绑定机器人、管理命令，提供访客 /myid 和管理员 /web 入口。
- 会话标题和联系人详情支持一键复制 TG ID，点击公开用户名可直接打开 Telegram。
- 支持本地验证与 Cloudflare Turnstile，保存前可测试域名和密钥。
- 支持主备多模态审核、短时合并、分条广告回撤、人工复核和误判放行。
- 新增安全中心、服务检测、用量统计、会话导出与加密异地备份。

全新安装默认绑定 127.0.0.1 的 13333 端口。安装脚本不迁移旧数据库，也不会删除已有部署。
