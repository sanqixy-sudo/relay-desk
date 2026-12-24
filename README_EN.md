# Relay Desk

[简体中文](README.md) · [Deployment guide in Chinese](docs/DOCKER.md) · [Release notes](CHANGELOG.md)

A self-hosted Telegram support inbox for one bot and one administrator. Reply from Telegram or the browser, review quarantined messages, and use local challenges or Cloudflare Turnstile. Visitors only need a web page for Turnstile.

![Support inbox with sample messages](docs/images/inbox.png)

## Install

Use a Linux host with Docker Engine, Compose v2, Bash, curl and tar. Review [the installer](install.sh) and run as root.

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.3/install.sh | bash
```

The installer verifies the published image against SHA256SUMS (or builds the tagged source locally when the manifest is unavailable), checks the service on `127.0.0.1:13333` and prints a 15-minute setup code. The Compose project lives in `/opt/relay-desk`. Reverse proxy a dedicated HTTPS domain with WebSocket support to the loopback address. For a bridge-network proxy, use a shared private Docker network and upstream `http://relay:8090`.

Create the owner account, enter the bot token, send `/myid` to the bot, and confirm the numeric ID in the web UI and Telegram. Save the public HTTPS URL and enable `/web` for the administrator. Keep the data and master key volumes backed up separately.

## Upgrade a default v2.2.0, v2.2.1 or v2.2.2 installation

Run as root on the same server. The installer takes a database snapshot, retains both volumes and checks service health. Refresh the browser after the upgrade.

```bash
curl -fsSL https://raw.githubusercontent.com/sanqixy-sudo/relay-desk/v2.2.3/install.sh | bash -s -- --upgrade
```

Bot, AI, Turnstile and remote backup credentials are masked by default. Click the eye to reveal and copy one value. It hides after 30 seconds or when you leave the page.

Passwords must contain at least six characters. An authenticated session can change account settings and export data without another password prompt. Sign out on shared devices.

AI moderation is off by default. When enabled, text, photos and context can be sent to the selected primary or fallback provider. Inform users before enabling this feature. High-confidence spam can trigger a best-effort recall of recent messages from the same visitor. Review the entire group before releasing a false positive.

Built with FastAPI, SQLite, Vue 3 and shadcn-vue. Derived from [17sho/telegram-support-relay-bot](https://github.com/17sho/telegram-support-relay-bot). [MIT](LICENSE) · [Credits](NOTICE.md).
