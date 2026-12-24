"""Telegram private command scopes, contact shortcuts and admin Mini App links."""

import asyncio
import html
from urllib.parse import urlencode

from telegram import (
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    MenuButtonCommands,
    MenuButtonWebApp,
    WebAppInfo,
)
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keys
from telegram.error import TelegramError

import bot
import operations
from store import audit, cfg, first, get, put, rows, run

PUBLIC = {
    "start": "开始使用",
    "myid": "查看我的 Telegram ID",
    "help": "使用说明",
    "verify": "人机验证",
    "status": "联系状态与限制",
}
ADMIN = {
    "web": "打开管理台",
    "ping": "检测服务延迟",
    "stats": "今日统计",
    "broadcast": "预览并确认群发",
    "backup": "立即备份",
    "export": "导出聊天记录",
    "cancel": "取消当前操作",
    "dashboard": "今日概览",
    "sessions": "最近会话",
    "unread": "未读消息",
    "review": "待复核广告",
    "search": "搜索联系人",
    "select": "选中会话",
    "history": "会话历史",
    "block": "屏蔽联系人",
    "unblock": "解除屏蔽",
    "blocked": "屏蔽名单",
    "whitelist": "广告白名单",
    "settings": "机器人设置",
    "cleanup": "清理记录",
    "myid": "查看我的 ID",
    "help": "管理员帮助",
    "start": "机器人状态",
}
lock = asyncio.Lock()


def url(page="home", uid=None):
    query = {"page": page}
    if uid is not None:
        query["uid"] = uid
    return cfg.public_url + "/mini?" + urlencode(query)


def button(label, page, uid=None):
    return Button(label, web_app=WebAppInfo(url(page, uid)))


def available():
    return bool(cfg.public_url and cfg.mini_enabled)


def preview():
    return {"public": PUBLIC, "admin": ADMIN, "sync": get("commands", {})}


def remember_previous(new):
    old = get("admin")
    if old and old != new:
        put("old_admins", list(set(get("old_admins", [])) | {old}))


async def sync(tg, *, cleanup_only=False):
    async with lock:
        stage = "清除旧管理员菜单"
        try:
            previous = get("old_admins", [])
            for uid in previous.copy():
                if uid != bot.ADMIN_ID:
                    await tg.delete_my_commands(scope=BotCommandScopeChat(uid))
                    await tg.set_chat_menu_button(
                        chat_id=uid, menu_button=MenuButtonCommands()
                    )
                previous.remove(uid)
                put("old_admins", previous)
            if cleanup_only:
                return
            admin = bot.ADMIN_ID
            public = PUBLIC if admin else {"myid": PUBLIC["myid"]}
            scopes = [(BotCommandScopeAllPrivateChats(), public, "访客命令")]
            if admin:
                scopes.append((BotCommandScopeChat(admin), ADMIN, "管理员命令"))
            for scope, commands, stage in scopes:
                await tg.set_my_commands(list(commands.items()), scope=scope)
                result = await tg.get_my_commands(scope=scope)
                if [(c.command, c.description) for c in result] != list(
                    commands.items()
                ):
                    raise ValueError("命令回读不一致")
            stage = "菜单按钮"
            await tg.set_chat_menu_button(menu_button=MenuButtonCommands())
            if admin:
                admin_menu = (
                    MenuButtonWebApp("管理台", WebAppInfo(url()))
                    if available() and cfg.menu == "web"
                    else MenuButtonCommands()
                )
                await tg.set_chat_menu_button(chat_id=admin, menu_button=admin_menu)
            put("synced_admin", admin)
            put("menu_version", operations.VERSION)
            outcome = {
                "ok": True,
                "message": "已同步并核对命令列表"
                if admin
                else "已推送 /myid，待绑定管理员",
            }
        except (TelegramError, ValueError, TypeError, OSError) as exc:
            reason = (
                type(exc).__name__
                if not isinstance(exc, ValueError)
                else "命令回读不一致"
            )
            outcome = {"ok": False, "message": f"{stage}失败 · {reason}"}
        outcome["time"] = bot.now()
        put("commands", outcome)
        audit("命令同步", outcome["message"])
        return outcome


def dashboard():
    info = first("""SELECT (SELECT count(*) FROM users) contacts,(SELECT sum(unread_count) FROM users) unread,
        (SELECT count(*) FROM inbox WHERE status='held' AND bundle IS NULL) held,
        (SELECT count(*) FROM messages WHERE created_at>=date('now','localtime')) today""")
    return (
        f"🖥 {cfg.bot_name or 'Relay Desk'} 管理中心\n\n机器人 · {bot.desk.state}\n"
        f"今日消息 {info['today']}   ·   未读 {info['unread'] or 0}\n"
        f"待复核 {info['held']}   ·   联系人 {info['contacts']}"
    )


def verification(uid):
    row = bot.get_user_status(uid)
    if bot.is_blocked(uid):
        return "已屏蔽"
    if bot.is_verification_locked(uid):
        return "验证锁定"
    if row and row["verify_exempt"]:
        return "验证豁免"
    if cfg.captcha == "off":
        return "无需验证"
    return "已验证" if bot.is_verified(uid) else "待验证"


def trusted(uid):
    return bool(first("SELECT 1 FROM contacts WHERE user_id=? AND trusted=1", uid))


def trust(uid, enabled):
    run(
        "INSERT INTO contacts(user_id,trusted) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET trusted=excluded.trusted",
        uid,
        int(enabled),
    )
    audit("加入白名单" if enabled else "移出白名单", uid)


def contact_keys(uid, selected=False):
    choices = [
        [
            Button(
                "取消选中" if selected else "💬 回复会话",
                callback_data=f"{'unselect' if selected else 'select'}:{uid}",
            )
        ],
        [Button("📜 历史记录", callback_data=f"history_open:{uid}:0")],
    ]
    if available():
        choices[0].append(button("🌐 网页查看", "chat", uid))
        choices[1].append(button("👤 用户详情", "contact", uid))
    else:
        choices[1].append(Button("联系人设置", callback_data=f"session:{uid}"))
    active = trusted(uid)
    choices.append(
        [
            Button(
                "移出白名单" if active else "🛡 白名单",
                callback_data=f"trust:{uid}:{int(not active)}",
            ),
            Button("🚫 屏蔽", callback_data=f"block:{uid}"),
        ]
    )
    choices.append([Button("更多管理操作", callback_data=f"session:{uid}")])
    return Keys(choices)


def header(msg, label):
    uid = msg.chat_id
    data = first("SELECT note,tag FROM contacts WHERE user_id=?", uid) or {}
    meta = " · ".join(filter(None, [data.get("note"), data.get("tag")]))
    user = msg.from_user
    title = html.escape(user.full_name[:120])
    handle = f" · @{html.escape(user.username)}" if user.username else ""
    tag = f"\n🏷 {html.escape(meta[:120])}" if meta else ""
    content = html.escape(bot.message_text(msg)[:3200] or bot.message_kind(msg))
    return (
        f"<b>{title}</b>{handle} · <code>{uid}</code>{tag}\n"
        f"🛡 {verification(uid)} · {html.escape(label)}\n\n{content}"
    )


async def command(update, context):
    msg = update.effective_message
    uid = update.effective_user.id
    cmd = msg.text.split()[0][1:].split("@")[0].lower()
    if not bot.is_admin(uid):
        if cmd == "help":
            await msg.reply_text(
                "私聊发送文字或媒体即可留言。\n/start 开始使用\n/myid 查询 ID\n/verify 完成验证\n/status 查看状态\n\n"
                + ("👌 或 " if cfg.receipt == "reaction" else "")
                + cfg.delivered_text
                + " 表示已转交管理员，并不代表已读。疑似广告将等待人工复核。"
            )
        elif cmd == "status":
            await msg.reply_text(
                f"联系状态 · {verification(uid)}\n每分钟最多 {cfg.limit} 条，连续验证失败 {cfg.attempts} 次将暂停 {cfg.lock_hours} 小时。"
            )
        elif cmd == "verify":
            if (
                bot.is_blocked(uid)
                or bot.is_verification_locked(uid)
                or bot.is_verified(uid)
            ):
                return await msg.reply_text(verification(uid))
            if bot.challenge_pending(bot.get_user_status(uid)):
                return await msg.reply_text(
                    "请完成上方验证，过期后可再次发送 /verify。"
                )
            bot.upsert_user(update.effective_user)
            await bot.send_challenge(msg, uid)
        return
    if cmd == "help":
        return await bot.admin_help(update, context)
    if cmd == "ping":
        checks = await operations.diagnose(ping=True)
        return await msg.reply_text(
            "\n".join(
                r["name"]
                + " · "
                + (
                    str(r["ms"]) + " ms"
                    if r["ok"]
                    else "未配置"
                    if r["ok"] is None
                    else "连接失败"
                )
                for r in checks
            )
        )
    if cmd == "stats":
        usage = operations.stats(1)["usage"]
        return await msg.reply_text(
            dashboard()
            + f"\nAI 调用 {sum(r['calls'] for r in usage)} · 估算费用 {sum(r['cost'] or 0 for r in usage):.4f}"
        )
    if cmd == "backup":
        path = await operations.snapshot()
        return await msg.reply_text(
            "本地快照已保存 · "
            + path.name
            + (" · 请在网页检查异地备份结果" if cfg.remote != "off" else "")
        )
    if cmd == "cancel":
        run("DELETE FROM admin_state WHERE admin_id=?", uid)
        run(
            "UPDATE broadcasts SET state='cancelled' WHERE owner=? AND state IN ('running','draft')",
            uid,
        )
        return await msg.reply_text("已取消会话选中及未完成的群发。")
    if cmd == "broadcast":
        try:
            job = operations.draft(msg.text.partition(" ")[2])
        except ValueError as exc:
            return await msg.reply_text(str(exc) + "。用法 /broadcast 通知内容")
        key = job["id"]
        return await msg.reply_text(
            f"将向 {job['count']} 位联系人群发上方命令中的内容，确认后立即发送。两分钟内有效。",
            reply_markup=Keys(
                [
                    [
                        Button("确认群发", callback_data="broadcast:confirm:" + key),
                        Button("取消", callback_data="broadcast:cancel:" + key),
                    ]
                ]
            ),
        )
    if cmd == "export":
        target = bot.parse_user_id(context.args)
        if not target:
            return await msg.reply_text(
                "用法 /export 用户ID。全量导出请在管理台的「数据备份」中下载记录。"
            )
        data = bytearray()
        for line in operations.export(target):
            data.extend(line)
            if len(data) > 15 * 1024**2:
                return await msg.reply_text("导出过大，请使用网页导出。")
        if not data:
            return await msg.reply_text("没有聊天记录")
        audit("导出会话", target)
        return await msg.reply_document(
            bytes(data), filename=f"chat-{target}.jsonl", protect_content=True
        )
    if cmd == "whitelist":
        args = context.args
        if len(args) == 2 and args[0] in ("add", "remove"):
            target = bot.parse_user_id(args[1:])
            if target and first("SELECT 1 FROM users WHERE user_id=?", target):
                trust(target, args[0] == "add")
                return await msg.reply_text(f"已更新用户 {target} 的广告白名单状态")
        items = rows(
            "SELECT user_id FROM contacts WHERE trusted=1 ORDER BY user_id LIMIT 50"
        )
        return await msg.reply_text(
            "广告白名单（最多显示 50 人）\n"
            + (", ".join(str(r["user_id"]) for r in items) or "暂无")
            + "\n/whitelist add 用户ID\n/whitelist remove 用户ID"
        )
    if cmd == "unread":
        users = rows(
            "SELECT * FROM users WHERE unread_count>0 ORDER BY updated_at DESC LIMIT 20"
        )
        choices = [
            [
                Button(
                    f"{r['first_name'] or r['user_id']} · {r['unread_count']} 条"[:60],
                    callback_data=f"session:{r['user_id']}",
                )
            ]
            for r in users
        ]
        if available():
            choices.append([button("全部未读", "unread")])
        return await msg.reply_text(
            "最近未读会话" if users else "暂无未读消息",
            reply_markup=Keys(choices) if choices else None,
        )
    if cmd not in ("dashboard", "web", "settings", "review"):
        return
    if not available():
        return await msg.reply_text(
            dashboard()
            + "\n\n请在网页「机器人设置」填写本站 HTTPS 地址并开启 Telegram 管理台。"
        )
    keys = dashboard_keys()
    if cmd in ("review", "settings"):
        keys = Keys(
            [[button("打开广告复核" if cmd == "review" else "打开机器人设置", cmd)]]
        )
    await msg.reply_text(dashboard(), reply_markup=keys)


def dashboard_keys():
    return Keys(
        [
            [button("🖥 打开管理台", "home")],
            [button("💬 未读消息", "unread"), button("🛡 广告复核", "review")],
            [button("👥 用户管理", "contacts"), button("📊 数据统计", "stats")],
            [
                button("⚙️ 系统设置", "settings"),
                Button("🔄 刷新状态", callback_data="dashboard_refresh"),
            ],
        ]
    )
