"""Telegram lifecycle, one-use confirmations and durable delivery queue."""

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import sys
import time
from datetime import datetime
from urllib.parse import parse_qsl, urlsplit

import httpx
from telegram import Bot, ReplyParameters, WebAppInfo
from telegram import InlineKeyboardButton as Button
from telegram import InlineKeyboardMarkup as Keys
from telegram.error import TelegramError

import bot
import menu
import moderation
import operations
import store
from store import audit, cfg, first, get, put, run

app = None
name = ""
state = "未配置"
tickets = {}
wake = asyncio.Event()
lifecycle = asyncio.Lock()


def client():
    if not app or not app.running:
        raise ValueError("机器人未连接")
    return app.bot


async def check_token(token):
    async with Bot(token) as candidate:
        if (await candidate.get_webhook_info()).url:
            raise ValueError("该机器人已有 Webhook，请先解除原绑定")
        return candidate.id, candidate.username


async def stop():
    global app, state
    if app:
        if app.updater.running:
            await app.updater.stop()
        if app.running:
            await app.stop()
        await app.shutdown()
        app = None
    state = "已停止"


def alert(kind):
    if cfg.alerts:
        run(
            """INSERT INTO notices(kind,created) VALUES(?,?) ON CONFLICT(kind) DO UPDATE SET created=excluded.created,sent=0
          WHERE notices.created<excluded.created-600""",
            kind,
            time.time(),
        )


def polling_error(exc):
    global state
    state = "轮询异常"
    alert("Telegram 轮询异常")
    audit(state, type(exc).__name__)


async def restart():
    global app, name, state
    async with lifecycle:
        await stop()
        bot.desk = sys.modules[__name__]
        bot.BOT_TOKEN = get("token", "")
        bot.ADMIN_ID = get("admin", 0)
        if not bot.BOT_TOKEN:
            state = "未配置"
            return
        state = "连接中"
        try:
            app = bot.application()
            await app.initialize()
            name = app.bot.username
            if (await app.bot.get_webhook_info()).url:
                raise ValueError("Webhook")
            await app.start()
            await app.updater.start_polling(
                drop_pending_updates=False,
                bootstrap_retries=0,
                error_callback=polling_error,
            )
            state = "运行中" if bot.ADMIN_ID else "待绑定"
            audit(state, name)
            if get("old_admins") or (
                cfg.auto_commands
                and (
                    get("synced_admin") != bot.ADMIN_ID
                    or get("menu_version") != operations.VERSION
                )
            ):
                await menu.sync(app.bot, cleanup_only=not cfg.auto_commands)
        except (TelegramError, ValueError, RuntimeError, OSError) as exc:
            await stop()
            state = "连接异常"
            alert("机器人连接异常")
            audit(state, type(exc).__name__)


async def issue(kind, uid):
    for key, t in list(tickets.items()):
        if t["expires"] <= time.time() or (kind == "bind" and t["kind"] == "bind"):
            tickets.pop(key, None)
    ticket = secrets.token_urlsafe(24)
    action = "绑定为唯一管理员" if kind == "bind" else "登录网页客服台"
    tickets[ticket] = {
        "kind": kind,
        "uid": uid,
        "expires": time.time() + 120,
        "ok": False,
    }
    await client().send_message(
        uid,
        f"请求{action} · {ticket[:6]}\n请核对网页验证码，仅确认自己发起的操作。两分钟有效。",
        reply_markup=Keys([[Button("本人确认", callback_data="desk:" + ticket)]]),
    )
    return ticket


async def confirm(query):
    ticket = query.data[5:]
    t = tickets.get(ticket)
    if (
        not t
        or query.from_user.id != t["uid"]
        or t["expires"] <= time.time()
        or t["ok"]
    ):
        return await query.answer("请求无效或已过期", show_alert=True)
    t["ok"] = True
    await query.answer("已确认，请返回网页")
    await query.edit_message_text("已确认 · " + ticket[:6])


def contact_button():
    return Keys([[Button("联系方式", url=cfg.contact)]]) if cfg.contact else None


async def challenge(msg, uid):
    nonce = secrets.token_urlsafe(24)
    run(
        "INSERT OR REPLACE INTO challenges VALUES(?,?,?)", nonce, uid, time.time() + 120
    )
    bot.store_challenge(uid, nonce)
    link = cfg.public_url + "/verify?nonce=" + nonce
    prompt = await msg.reply_text(
        cfg.verification_text,
        reply_markup=Keys([[Button("打开安全验证", web_app=WebAppInfo(url=link))]]),
    )
    run(
        "INSERT INTO cf_prompts(nonce,uid,mid) VALUES(?,?,?)",
        nonce,
        uid,
        prompt.message_id,
    )
    # Verification may finish before Telegram returns the send result.
    if not first("SELECT 1 FROM challenges WHERE nonce=?", nonce):
        await clear_cf_prompt(uid, nonce)


async def clear_cf_prompt(uid, nonce):
    row = first(
        "SELECT mid,attempts FROM cf_prompts WHERE uid=? AND nonce=?", uid, nonce
    )
    if not row:
        return
    # Claim before awaiting Telegram so maintenance cannot race the verifier.
    if not run(
        """UPDATE cf_prompts SET attempts=attempts+1,next_try=?
           WHERE uid=? AND nonce=? AND next_try<=?""",
        time.time() + 60,
        uid,
        nonce,
        time.time(),
    ):
        return
    try:
        async with asyncio.timeout(3):
            deleted = await client().delete_message(uid, row["mid"])
    except (TelegramError, ValueError, RuntimeError, TimeoutError):
        deleted = False
    if not deleted and row["attempts"] < 2:
        return
    if not deleted:
        audit("验证提示清理失败", uid)
    run("DELETE FROM cf_prompts WHERE uid=? AND nonce=?", uid, nonce)


async def cleanup_cf_prompts():
    for prompt in store.rows(
        """SELECT p.uid,p.nonce FROM cf_prompts p
           WHERE p.next_try<=? AND NOT EXISTS
           (SELECT 1 FROM challenges c WHERE c.nonce=p.nonce AND c.uid=p.uid)
           ORDER BY p.next_try LIMIT 20""",
        time.time(),
    ):
        await clear_cf_prompt(prompt["uid"], prompt["nonce"])


def identity(raw):
    pairs = parse_qsl(
        raw, strict_parsing=True, max_num_fields=32, keep_blank_values=True
    )
    data = dict(pairs)
    if not bot.BOT_TOKEN or len(data) != len(pairs):
        raise ValueError("身份无效")
    signature = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.digest(b"WebAppData", bot.BOT_TOKEN.encode(), "sha256")
    if not hmac.compare_digest(
        hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), signature
    ):
        raise ValueError("身份无效")
    if not 0 <= time.time() - int(data.get("auth_date", 0)) <= 300:
        raise ValueError("身份过期")
    return int(json.loads(data["user"])["id"])


async def siteverify(secret, token):
    async with httpx.AsyncClient(timeout=8) as http:
        r = await http.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": secret, "response": token},
        )
        r.raise_for_status()
        result = r.json()
    if not isinstance(result, dict):
        raise httpx.DecodingError("无效响应")
    return result


async def turnstile(data):
    uid = identity(data["initData"])
    nonce = data["nonce"]

    def valid():
        return (
            cfg.captcha == "turnstile"
            and not bot.is_blocked(uid)
            and not bot.is_verification_locked(uid)
            and first(
                "SELECT 1 FROM challenges WHERE uid=? AND nonce=? AND expires>?",
                uid,
                nonce,
                time.time(),
            )
        )

    if not valid():
        raise ValueError("验证已失效")
    try:
        if data.get("load_failed"):
            if not cfg.cf_fallback:
                raise ValueError("组件未加载")
            async with httpx.AsyncClient(timeout=5) as http:
                probe = await http.get(
                    "https://challenges.cloudflare.com/turnstile/v0/api.js"
                )
                probe.raise_for_status()
            raise ValueError("请检查客户端网络")
        result = await siteverify(cfg.cf_secret, data["token"])
    except httpx.HTTPError:
        if cfg.cf_fallback and valid():
            return await fallback_question(uid, nonce)
        raise
    if (
        cfg.cf_fallback
        and valid()
        and "internal-error" in (result.get("error-codes") or [])
    ):
        return await fallback_question(uid, nonce)
    if not valid():
        raise ValueError("验证已失效")
    if not (
        result.get("success") is True
        and result.get("action") == "relay"
        and result.get("cdata") == nonce
        and result.get("hostname") == urlsplit(cfg.public_url).hostname
    ):
        audit("验证失败", uid)
        if bot.record_verification_failure(uid):
            await client().send_message(bot.ADMIN_ID, f"用户 {uid} 验证失败，已锁定。")
        raise ValueError("校验不通过")
    run("DELETE FROM challenges WHERE uid=?", uid)
    bot.set_verified(uid)
    bot.reset_rate_limit(uid)
    bot.reset_verification_failures(uid)
    released = verified(uid)
    await clear_cf_prompt(uid, nonce)
    if not released:
        await client().send_message(uid, cfg.verify_success)


def verified(uid):
    run("DELETE FROM fallback_challenges WHERE uid=?", uid)
    audit("验证通过", uid)
    count = run(
        "UPDATE inbox SET status='queued' WHERE status='waiting' AND expires>? AND uid=?",
        time.time(),
        uid,
    )
    wake.set()
    return count


def muted(uid):
    return bool(
        first(
            "SELECT 1 FROM contacts WHERE user_id=? AND muted_until>?", uid, time.time()
        )
    )


def local_fallback(uid):
    return cfg.cf_fallback and first(
        "SELECT 1 FROM fallback_challenges WHERE uid=? AND expires>?", uid, time.time()
    )


async def fallback_question(uid, nonce):
    if not run(
        "DELETE FROM challenges WHERE uid=? AND nonce=? AND expires>?",
        uid,
        nonce,
        time.time(),
    ):
        raise ValueError("验证过期")
    run(
        "INSERT OR REPLACE INTO fallback_challenges VALUES(?,?)", uid, time.time() + 120
    )
    question, keys = bot.create_challenge(uid, "add3")
    await client().send_message(
        uid, "Cloudflare 暂时不可用，请在聊天中验证。\n" + question, reply_markup=keys
    )
    await clear_cf_prompt(uid, nonce)
    audit("CF 切换本地验证", uid)
    return {"fallback": True}


async def slow_down(msg, uid):
    if first(
        "SELECT 1 FROM events WHERE event='触发限流' AND detail=? AND created_at>datetime('now','localtime','-10 seconds')",
        str(uid),
    ):
        return
    audit("触发限流", uid)
    if cfg.force_on_flood and cfg.captcha != "off":
        bot.force_reverify(uid)
    await msg.reply_text("发送过于频繁，请稍后重试。")


def penalize(uid, policy):
    if policy.penalty == "off":
        return
    run(
        "INSERT INTO contacts(user_id,strikes) VALUES(?,1) ON CONFLICT(user_id) DO UPDATE SET strikes=strikes+1",
        uid,
    )
    if (
        first("SELECT strikes FROM contacts WHERE user_id=?", uid)["strikes"]
        < policy.strikes
    ):
        return
    if policy.penalty == "block":
        bot.set_blocked(uid, True)
        audit("自动屏蔽", uid)
    else:
        run(
            "UPDATE contacts SET muted_until=? WHERE user_id=?",
            time.time() + policy.mute_minutes * 60,
            uid,
        )
        audit("自动禁言", uid)
    run("UPDATE contacts SET strikes=0 WHERE user_id=?", uid)


async def receive(msg):
    uid = msg.chat_id
    now = time.time()
    if first("SELECT 1 FROM inbox WHERE uid=? AND mid=?", uid, msg.message_id):
        return
    if muted(uid):
        if not first(
            "SELECT 1 FROM events WHERE event='禁言提示' AND detail=? AND created_at>datetime('now','localtime','-1 minute')",
            str(uid),
        ):
            audit("禁言提示", uid)
            await msg.reply_text("当前处于禁言期，请稍后再试。")
        return
    needs = not bot.is_verified(uid)
    if needs and first(
        "SELECT 1 FROM inbox WHERE uid=? AND status='waiting' AND expires>?", uid, now
    ):
        if not bot.challenge_pending(bot.get_user_status(uid)):
            await bot.send_challenge(msg, uid)
        return
    allowed, notify = bot.consume_rate_limit(uid)
    if not allowed:
        if notify:
            await slow_down(msg, uid)
        return
    media = int(bot.message_kind(msg) != "text")
    if cfg.burst or (media and cfg.media_limit):
        counts = first(
            """SELECT sum(media) media,sum(created_at>datetime('now','localtime','-5 seconds')) burst
          FROM inbox WHERE uid=? AND created_at>datetime('now','localtime','-1 minute')""",
            uid,
        )
        if (
            media and cfg.media_limit and (counts["media"] or 0) >= cfg.media_limit
        ) or (cfg.burst and (counts["burst"] or 0) >= cfg.burst):
            return await slow_down(msg, uid)
    text = bot.message_text(msg)
    if (
        cfg.duplicate
        and text
        and first(
            """SELECT
            (SELECT count(*) FROM messages WHERE user_id=? AND direction='user' AND text=?
              AND created_at>=datetime('now','localtime','-1 minute')) +
            (SELECT count(*) FROM inbox WHERE uid=? AND status IN ('held','queued','checking','approved')
              AND created_at>=datetime('now','localtime','-1 minute')
              AND coalesce(json_extract(body,'$.text'),json_extract(body,'$.caption'))=?) n""",
            uid,
            text,
            uid,
            text,
        )["n"]
        >= cfg.duplicate
    ):
        return await slow_down(msg, uid)
    run(
        "INSERT OR IGNORE INTO inbox(uid,mid,body,status,expires,created_at,media,arrived) VALUES(?,?,?,?,?,?,?,?)",
        uid,
        msg.message_id,
        msg.to_json(),
        "waiting" if needs else "queued",
        now + 300,
        bot.now(),
        media,
        now,
    )
    if not needs and cfg.level != "off" and cfg.merge_seconds and not menu.trusted(uid):
        run(
            """UPDATE inbox SET retry_at=min(expires-300+12,?) WHERE uid=? AND status='queued' AND tries=0 AND expires>?""",
            now + cfg.merge_seconds,
            uid,
            now + 288,
        )
    if needs:
        if not bot.challenge_pending(bot.get_user_status(uid)):
            await bot.send_challenge(
                msg, uid, "首条消息暂存 5 分钟，验证通过后自动发送，请先验证"
            )
        else:
            await msg.reply_text(
                "首条消息已暂存，请完成上方验证，后续消息请在验证通过后发送。"
            )
    wake.set()


async def quiet(fn, *args, **kwargs):
    try:
        return await fn(*args, **kwargs)
    except TelegramError:
        return None


async def reply(tg, uid, mid, text):
    return await quiet(
        tg.send_message,
        uid,
        text,
        reply_parameters=ReplyParameters(
            message_id=mid, allow_sending_without_reply=True
        ),
        disable_notification=True,
    )


async def clear_notice(tg, uid, mid, field):
    if field not in {"progress_id", "notice_id"}:
        raise ValueError("Unknown notice")
    item = first(f"SELECT {field} FROM inbox WHERE uid=? AND mid=?", uid, mid)
    if item and item[field]:
        if await quiet(tg.delete_message, uid, item[field]):
            run(
                f"UPDATE inbox SET {field}=NULL WHERE uid=? AND mid=? AND {field}=?",
                uid,
                mid,
                item[field],
            )
        else:
            audit("提示清理失败", uid)


def collect(item, msg, policy):
    """Only the UID's worker can collect pending siblings. Never include an approved item."""
    text = moderation.enrich(msg)
    picture = msg.photo[-1] if msg.photo else None
    siblings = []
    if policy.merge_seconds and policy.level != "off":
        for row in store.rows(
            """SELECT mid,status,body,expires FROM inbox WHERE uid=? AND rowid>(
              SELECT rowid FROM inbox WHERE uid=? AND mid=?) AND status IN ('queued','approved','waiting')
              ORDER BY rowid LIMIT 7""",
            item["uid"],
            item["uid"],
            item["mid"],
        ):
            if row["status"] != "queued" or row["expires"] - item["expires"] > 12:
                break
            other = bot.Message.de_json(json.loads(row["body"]), None)
            part = moderation.enrich(other)
            if len(text) + len(part) > 3800 or (picture and other.photo):
                break
            if other.photo:
                picture = other.photo[-1]
            text += "\n" + part
            siblings.append(row["mid"])
    return text, picture, siblings


def context_for(uid):
    recent = store.rows(
        """SELECT text FROM messages WHERE user_id=? AND direction='user' AND delivery_status='delivered' AND retracted_at IS NULL
        AND created_at>datetime('now','localtime','-60 seconds') ORDER BY id DESC LIMIT 5""",
        uid,
    )
    return "\n".join((r["text"] or "")[:160] for r in reversed(recent))


async def recall_previous(tg, item, policy):
    """Recall only verified copies sent by this relay since the last admin reply."""
    admin = bot.ADMIN_ID
    uid, mid = item["uid"], item["mid"]
    previous = store.rows(
        """SELECT i.mid,i.message_id,i.copy_id,i.ok_reply,i.ok_reaction,m.admin_message_id
        FROM inbox i JOIN messages m ON m.id=i.message_id AND m.user_id=i.uid
        WHERE i.uid=? AND i.recipient=? AND i.status='done' AND i.body!=''
          AND i.manual=0 AND m.direction='user' AND m.delivery_status='delivered'
          AND i.rowid<(SELECT rowid FROM inbox WHERE uid=? AND mid=?)
          AND i.arrived BETWEEN ? AND ? AND NOT EXISTS(
            SELECT 1 FROM messages r WHERE r.user_id=i.uid AND r.direction='admin' AND r.id>m.id)
          ORDER BY i.rowid DESC LIMIT ?""",
        uid,
        admin,
        uid,
        mid,
        item["arrived"] - policy.recall_seconds,
        item["arrived"],
        policy.recall_limit,
    )
    removed = failed = 0
    for row in previous:
        if (
            admin != bot.ADMIN_ID
            or menu.trusted(uid)
            or first(
                "SELECT 1 FROM messages WHERE direction='admin' AND user_id=? AND id>?",
                uid,
                row["message_id"],
            )
        ):
            break
        ids = [number for number in (row["copy_id"], row["admin_message_id"]) if number]
        if not ids or any(
            bot.resolve_admin_reply(admin, number) != uid for number in ids
        ):
            failed += 1
            continue
        deleted = []
        for number in ids:
            if await quiet(tg.delete_message, admin, number):
                deleted.append(number)
        if len(deleted) < len(ids):
            failed += 1
        else:
            removed += 1
        if not deleted:
            continue
        # Preserve any surviving ID on a partial failure. Releasing sends missing parts only.
        with bot.db() as db:
            db.executemany(
                "DELETE FROM admin_message_map WHERE admin_chat_id=? AND admin_message_id=? AND user_id=?",
                [(admin, n, uid) for n in deleted],
            )
            db.execute(
                "UPDATE messages SET delivery_status='held',assessment=?,admin_message_id=? WHERE id=?",
                (
                    "已回撤待复核" if len(deleted) == len(ids) else "部分回撤待复核",
                    None
                    if row["admin_message_id"] in deleted
                    else row["admin_message_id"],
                    row["message_id"],
                ),
            )
            db.execute(
                """UPDATE inbox SET status='held',bundle=?,copy_id=?,assessment='疑似广告',ok_reaction=0,ok_reply=NULL
                WHERE uid=? AND mid=?""",
                (
                    mid,
                    None if row["copy_id"] in deleted else row["copy_id"],
                    uid,
                    row["mid"],
                ),
            )
            db.execute(
                "UPDATE users SET unread_count=max(0,unread_count-1) WHERE user_id=?",
                (uid,),
            )
        if row["ok_reaction"]:
            await quiet(tg.set_message_reaction, uid, row["mid"], [])
        if row["ok_reply"]:
            await quiet(tg.delete_message, uid, row["ok_reply"])
    if removed:
        audit("广告前文已回撤", uid)
    if failed:
        audit("广告前文回撤不完整", uid)
    return (
        f"前文回撤成功 {removed} 条，失败或不完整 {failed} 条"
        if removed or failed
        else ""
    )


async def screen(item, tg, text, msg):
    uid, mid = item["uid"], item["mid"]
    policy = cfg.model_copy()
    allowed = menu.trusted(uid)
    report = {
        "assessment": "白名单"
        if allowed
        else "未启用审核"
        if policy.level == "off"
        else "本地放行"
        if text
        else "无文本"
    }

    async def progress():
        report["assessment"] = "AI 审核中"
        if policy.show_progress:
            sent = await reply(tg, uid, mid, policy.progress_text)
            if sent and policy.remove_progress:
                run(
                    "UPDATE inbox SET progress_id=? WHERE uid=? AND mid=?",
                    sent.message_id,
                    uid,
                    mid,
                )

    text, picture, siblings = collect(item, msg, policy)
    context = (
        context_for(uid)
        if policy.merge_seconds and policy.level != "off" and not allowed
        else ""
    )
    if (
        policy.campaign_filter
        and policy.merge_seconds
        and policy.level != "off"
        and not allowed
        and re.fullmatch(
            r"(?:这个|大家)?(?:别忘了|记得|请)?(?:收藏|关注|保存)(?:下|一下|哦)?[ 。！!~]*",
            text,
        )
        and first(
            "SELECT 1 FROM reviews WHERE uid=? AND category='营销引流' AND action='待复核' AND created_at>=datetime('now','localtime','-1 minute')",
            uid,
        )
    ):
        report["followup"] = True
    photo = None
    if picture:

        async def download():
            f = await tg.get_file(picture.file_id)
            if (f.file_size or 0) > 8 * 1024**2:
                raise ValueError("图片超限")
            return await f.download_as_bytearray()

        photo = (picture.file_unique_id, download)
    try:
        verdict = await moderation.inspect(
            policy,
            text,
            allowed,
            before_request=progress,
            report=report,
            photo=photo,
            context=context,
        )
    finally:
        await clear_notice(tg, uid, mid, "progress_id")
    if report.get("fault"):
        alert("AI 服务异常")
        if policy.ai_failure == "retry" and item["tries"] < policy.retries:
            run(
                "UPDATE inbox SET status='queued',tries=tries+1,retry_at=? WHERE uid=? AND mid=?",
                time.time() + policy.retry_seconds,
                uid,
                mid,
            )
            audit("AI 等待重试", uid)
            return None
    if not verdict:
        run("UPDATE contacts SET strikes=0 WHERE user_id=? AND strikes>0", uid)
        with bot.db() as db:
            db.executemany(
                "UPDATE inbox SET status='approved',retry_at=0,assessment=? WHERE uid=? AND mid=? AND status='queued'",
                [(report["assessment"], uid, x) for x in siblings],
            )
        return report["assessment"]
    # Finish user feedback before making the moderation item actionable.
    if policy.held_reaction and await quiet(
        tg.set_message_reaction, uid, mid, policy.held_reaction
    ):
        run("UPDATE inbox SET reacted=1 WHERE uid=? AND mid=?", uid, mid)
    notice = await reply(
        tg,
        uid,
        mid,
        "审核服务暂时不可用，消息已提交人工复核。"
        if report.get("fault")
        else policy.held_text,
    )
    notice_id = notice.message_id if notice else None
    with bot.db() as db:
        db.execute(
            "UPDATE inbox SET status='holding',score=?,category=?,reason=?,notice_id=?,assessment='疑似广告' WHERE uid=? AND mid=?",
            (verdict.score, verdict.category, verdict.reason, notice_id, uid, mid),
        )
        db.executemany(
            "UPDATE inbox SET status='held',bundle=?,assessment='疑似广告' WHERE uid=? AND mid=? AND status='queued'",
            [(mid, uid, x) for x in siblings],
        )
        db.execute(
            "INSERT OR REPLACE INTO reviews(uid,mid,score,category,reason,created_at,fingerprint) VALUES(?,?,?,?,?,?,?)",
            (
                uid,
                mid,
                verdict.score,
                verdict.category,
                verdict.reason,
                bot.now(),
                report.get("fingerprint", ""),
            ),
        )
    result = ""
    try:
        if (
            policy.recall_ads
            and not report.get("fault")
            and verdict.score >= policy.recall_score
        ):
            result = await recall_previous(tg, item, policy)
    except asyncio.CancelledError:
        result = "回撤中断，请核对 Telegram"
        raise
    finally:
        run(
            "UPDATE inbox SET status='held',recall=? WHERE uid=? AND mid=? AND status='holding'",
            result,
            uid,
            mid,
        )
    if report.get("fault"):
        audit("故障转人工", uid)
    else:
        penalize(uid, policy)
        audit("广告隔离", uid)
    if policy.notify_held:
        markup = (
            Keys([[menu.button("打开复核", "review")]]) if menu.available() else None
        )
        await quiet(
            tg.send_message,
            bot.ADMIN_ID,
            f"🛡️ 用户 {uid} 的消息已隔离，风险分 {verdict.score}。使用 /review 复核。",
            reply_markup=markup,
        )
    return None


async def deliver(item, tg):
    uid, mid = item["uid"], item["mid"]
    msg = bot.Message.de_json(json.loads(item["body"]), tg)
    text, kind = bot.message_text(msg), bot.message_kind(msg)
    if bot.is_blocked(uid):
        run("DELETE FROM inbox WHERE uid=? AND mid=?", uid, mid)
        return
    if item["status"] == "queued":
        assessment = await screen(item, tg, text, msg)
        if assessment is None:
            return
    else:
        assessment = (
            "人工放行"
            if item["assessment"] == "疑似广告"
            else item["assessment"] or "人工重试"
        )
    if bot.is_blocked(uid):
        run("DELETE FROM inbox WHERE uid=? AND mid=?", uid, mid)
        return
    if not run(
        "UPDATE inbox SET status='sending',assessment=? WHERE uid=? AND mid=? AND status='checking'",
        assessment,
        uid,
        mid,
    ):
        return
    row = item["message_id"]
    if row and first(
        "SELECT id FROM messages WHERE id=? AND delivery_status='held'", row
    ):
        bot.mark_unread(uid)
    if not row or not first("SELECT 1 FROM messages WHERE id=?", row):
        row = bot.save_message(
            uid, "user", kind, text, bot.file_id_for(msg), user_message_id=mid
        )
        run("UPDATE inbox SET message_id=? WHERE uid=? AND mid=?", row, uid, mid)
        bot.mark_unread(uid)
    run(
        "UPDATE messages SET delivery_status='pending',assessment=? WHERE id=?",
        assessment,
        row,
    )
    admin = bot.ADMIN_ID
    if not first("SELECT admin_message_id FROM messages WHERE id=?", row)[
        "admin_message_id"
    ]:
        selected = first(
            "SELECT 1 FROM admin_state WHERE admin_id=? AND selected_user_id=?",
            admin,
            uid,
        )
        sent = await tg.send_message(
            admin,
            menu.header(msg, assessment),
            parse_mode="HTML",
            reply_markup=menu.contact_keys(uid, bool(selected)),
        )
        bot.save_admin_message_map(admin, sent.message_id, uid)
        run("UPDATE messages SET admin_message_id=? WHERE id=?", sent.message_id, row)
    if (kind != "text" or len(text) > 3200) and not item["copy_id"]:
        forwarded = await (
            tg.copy_message if cfg.anonymous_media else tg.forward_message
        )(admin, uid, mid)
        bot.save_admin_message_map(admin, forwarded.message_id, uid)
        run(
            "UPDATE inbox SET copy_id=? WHERE uid=? AND mid=?",
            forwarded.message_id,
            uid,
            mid,
        )
    with bot.db() as db:
        db.execute(
            "UPDATE messages SET delivery_status='delivered',delivered_count=1 WHERE id=?",
            (row,),
        )
        db.execute(
            "UPDATE inbox SET status='done',body=?,recipient=?,expires=? WHERE uid=? AND mid=?",
            (
                item["body"]
                if cfg.recall_ads
                and not item["manual"]
                and cfg.level != "off"
                and assessment != "白名单"
                else "",
                admin,
                time.time() + 86400,
                uid,
                mid,
            ),
        )
    audit("送达", uid)
    if item["reacted"] and await quiet(tg.set_message_reaction, uid, mid, []):
        run("UPDATE inbox SET reacted=0 WHERE uid=? AND mid=?", uid, mid)
    await clear_notice(tg, uid, mid, "notice_id")
    reacted = cfg.receipt == "reaction" and await quiet(
        tg.set_message_reaction, uid, mid, "👌"
    )
    receipt = None if reacted else await reply(tg, uid, mid, cfg.delivered_text)
    run(
        "UPDATE inbox SET ok_reaction=?,ok_reply=? WHERE uid=? AND mid=?",
        int(bool(reacted)),
        receipt.message_id if receipt else None,
        uid,
        mid,
    )
    if not reacted and not receipt:
        audit("回执发送失败", uid)
    if (
        cfg.offline
        and cfg.away
        and not first(
            "SELECT 1 FROM events WHERE event='离线回复' AND detail=? AND created_at>datetime('now','localtime','-1 hour')",
            str(uid),
        )
    ):
        await quiet(tg.send_message, uid, cfg.away)
        audit("离线回复", uid)


async def worker():
    """Claim up to the live limit, never run two deliveries for one chat."""
    active = {}
    try:
        while True:
            wake.clear()
            for uid, task in list(active.items()):
                if task.done():
                    del active[uid]
                    task.result()
            while len(active) < cfg.parallel and bot.ADMIN_ID and app and app.running:
                excluded = ",".join("?" for _ in active) or "NULL"
                skip = f"AND i.uid NOT IN ({excluded})" if active else ""
                item = first(
                    f"""SELECT i.* FROM inbox i WHERE i.status IN ('queued','approved') AND i.retry_at<=? {skip}
                    AND NOT EXISTS(SELECT 1 FROM inbox prior WHERE prior.uid=i.uid AND prior.rowid<i.rowid AND prior.status IN ('checking','queued','approved','sending'))
                    ORDER BY i.rowid LIMIT 1""",
                    time.time(),
                    *active,
                )
                if not item:
                    break
                if not run(
                    "UPDATE inbox SET status='checking' WHERE uid=? AND mid=? AND status=?",
                    item["uid"],
                    item["mid"],
                    item["status"],
                ):
                    continue
                task = asyncio.create_task(process(item))
                active[item["uid"]] = task
                task.add_done_callback(lambda _: wake.set())
            try:
                await asyncio.wait_for(wake.wait(), 1)
            except TimeoutError:
                pass
    finally:
        for task in active.values():
            task.cancel()
        await asyncio.gather(*active.values(), return_exceptions=True)


async def process(item):
    ids = item["uid"], item["mid"]
    try:
        await deliver(item, client())
    except (
        TelegramError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        OSError,
        sqlite3.Error,
    ) as exc:
        audit("投递失败", type(exc).__name__)
        if run(
            "UPDATE inbox SET status='failed' WHERE uid=? AND mid=? AND status IN ('sending','checking')",
            *ids,
        ):
            run(
                "UPDATE messages SET delivery_status='failed' WHERE id=(SELECT message_id FROM inbox WHERE uid=? AND mid=?)",
                *ids,
            )
            if app:
                await reply(app.bot, *ids, "消息暂未送达，已保存等待重试。")


async def maintenance():
    while True:
        try:
            if app and app.running:
                for old in store.rows(
                    "SELECT * FROM inbox WHERE progress_id IS NOT NULL AND status!='checking' LIMIT 10"
                ):
                    await clear_notice(app.bot, old["uid"], old["mid"], "progress_id")
            store.cleanup()
            if app and app.running:
                await cleanup_cf_prompts()
            today = datetime.now().date().isoformat()
            if cfg.backup and get("owner") and get("last_backup") != today:
                await operations.snapshot()
                put("last_backup", today)
            if cfg.update_check and get("last_check") != today:
                put("last_check", today)
                try:
                    if (await operations.release())["new"]:
                        alert("GitHub 有可用更新")
                except operations.FAILURES:
                    audit("版本检查失败")
            if state in ("连接异常", "轮询异常"):
                await restart()
        except (TelegramError, OSError, RuntimeError, sqlite3.Error) as exc:
            audit("维护失败", type(exc).__name__)
        await asyncio.sleep(60)
