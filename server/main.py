"""ASGI entry point. Run one worker per database and bot."""

import asyncio
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from telegram import ReplyParameters
from telegram.error import TelegramError
from webauthn.helpers.exceptions import WebAuthnException

import accounts
import bot
import menu
import moderation
import operations
import relay
import store
from accounts import private, require
from store import audit, cfg, first, get, put, rows, run


@asynccontextmanager
async def lifespan(app):
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    store.init(recover_queue=True)
    versions = get("versions", [])
    if not versions or versions[-1]["version"] != operations.VERSION:
        put(
            "versions",
            versions[-19:] + [{"version": operations.VERSION, "time": bot.now()}],
        )
    tasks = [
        asyncio.create_task(fn())
        for fn in (
            relay.restart,
            relay.worker,
            relay.maintenance,
            operations.dispatch,
            operations.notices,
        )
    ]
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await relay.stop()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
prefix = "/api/v1"
app.include_router(accounts.router, prefix=prefix)
api = APIRouter(prefix=prefix, dependencies=[Depends(private)])


def origin_ok(req):
    origin = req.headers.get("origin")
    if not origin:
        return req.scope["type"] == "http"
    if cfg.public_url:
        return origin == cfg.public_url
    host = req.headers.get("host", "")
    return origin == "https://" + host or (
        req.url.scheme in ("http", "ws") and origin == "http://" + host
    )


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method not in ("GET", "HEAD"):
        if not origin_ok(request) or request.headers.get("x-relay") != "1":
            return JSONResponse({"detail": "来源校验失败"}, 403)
        if int(request.headers.get("content-length", "0")) > 21 * 1024 * 1024:
            return JSONResponse({"detail": "文件过大"}, 413)
    try:
        result = await call_next(request)
    except (
        KeyError,
        ValueError,
        TypeError,
        OSError,
        TelegramError,
        WebAuthnException,
        httpx.HTTPError,
        httpx.InvalidURL,
        IndexError,
    ) as exc:
        logging.getLogger(__name__).warning("request failed: %s", type(exc).__name__)
        result = JSONResponse({"detail": "操作失败，请检查输入、权限或服务连接"}, 400)
    result.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; script-src 'self' https://telegram.org https://challenges.cloudflare.com; style-src 'self' 'unsafe-inline'; frame-src https://challenges.cloudflare.com; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        }
    )
    if request.url.path in ("/verify", "/mini"):
        del result.headers["X-Frame-Options"]
        result.headers["Content-Security-Policy"] = result.headers[
            "Content-Security-Policy"
        ].replace(
            "frame-ancestors 'none'",
            "frame-ancestors https://web.telegram.org https://*.web.telegram.org",
        )
    return result


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "参数无效"}, 422)


@app.get("/health")
async def health():
    return {"ok": first("SELECT 1 ok")["ok"] == 1}


@app.post(prefix + "/verify")
async def verify(request: Request, d: dict):
    accounts.limit(request, "verify", 30)
    return await relay.turnstile(d) or {"ok": True}


@app.get(prefix + "/verify")
async def verification_settings():
    return {"site_key": cfg.site_key if cfg.captcha == "turnstile" else ""}


def site_origin(request, value):
    origin = value.strip().rstrip("/")
    url = urlsplit(origin)
    require(
        url.scheme == "https"
        and url.hostname
        and url.netloc == url.hostname + (":" + str(url.port) if url.port else "")
        and not (url.path or url.fragment or url.query),
        "请填写完整的本站 HTTPS 域名，不含路径",
    )
    require(
        origin == request.headers.get("origin"),
        "域名不匹配，请从填写的 HTTPS 域名打开管理台",
    )
    return origin


# Admin probes never share a challenge, action or effect with visitor verification.
probes = {}


@api.post("/cf-test")
async def cf_test(request: Request, d: dict):
    accounts.limit(request, "cf-test", 20)
    origin = site_origin(request, d.get("public_url", ""))
    site = d.get("site_key", "").strip()
    secret = (d.get("cf_secret") or "").strip() or cfg.cf_secret
    require(site and secret, "请填写 Site Key 和 Secret Key")
    require(
        not any(
            key.startswith(("1x000000", "2x000000", "3x000000"))
            for key in (site, secret)
        ),
        "Cloudflare 演示密钥无法验证本站，请使用正式密钥",
    )
    now = time.monotonic()
    for nonce, (_, expires) in list(probes.items()):
        if expires <= now:
            del probes[nonce]
    binding = (accounts.current(request), origin, site, store.digest(secret))
    if "nonce" not in d:
        nonce = secrets.token_urlsafe(24)
        probes[nonce] = (binding, now + 300)
        return {"nonce": nonce, "site_key": site}
    nonce = d["nonce"]
    require(
        probes.get(nonce, (None,))[0] == binding, "测试已失效或配置已更改，请重新测试"
    )
    token = d.get("token")
    require(isinstance(token, str) and 0 < len(token) <= 2048, "未收到有效的验证令牌")
    del probes[nonce]
    try:
        result = await relay.siteverify(secret, token)
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "服务器无法核验，请检查与 Cloudflare 的连接后重试")
    if result.get("success") is not True:
        codes = result.get("error-codes") or []
        if "invalid-input-secret" in codes or "missing-input-secret" in codes:
            raise HTTPException(400, "Secret Key 无效，请检查私钥")
        if "timeout-or-duplicate" in codes:
            raise HTTPException(400, "验证令牌已过期或已使用，请重新测试")
        raise HTTPException(
            400, "Cloudflare 校验未通过，请检查两把密钥是否属于同一组件"
        )
    host = urlsplit(origin).hostname
    require(result.get("hostname") == host, "Cloudflare 返回的域名与本站不匹配")
    require(
        result.get("action") == "desk_test" and result.get("cdata") == nonce,
        "验证场景或测试标识不匹配，请重试",
    )
    return {"ok": True, "hostname": host}


CONFIG_SECRETS = {
    "api_key": "主接口 API Key",
    "fallback_key": "备用 API Key",
    "cf_secret": "Turnstile Secret Key",
    "remote_secret": "异地备份凭据",
}


@api.post("/settings/reveal/{field}")
async def reveal_secret(request: Request, field: str):
    accounts.limit(request, "reveal-secret", 30)
    if field == "token":
        label, value = "机器人 Token", get("token")
    elif field in CONFIG_SECRETS:
        label, value = CONFIG_SECRETS[field], getattr(cfg, field)
    else:
        raise HTTPException(404, "不支持查看此项")
    require(value, "尚未保存此项", 404)
    audit("查看凭据", label)
    return {"value": value}


@api.get("/settings")
async def settings():
    data = cfg.model_dump()
    secrets = {k: bool(data.pop(k)) for k in CONFIG_SECRETS}
    secrets["token"] = bool(get("token"))
    return {
        "config": data,
        "secrets": secrets,
        "admin": bot.ADMIN_ID,
        "name": relay.name,
        "state": relay.state,
        "default_prompt": store.PROMPT,
        "commands": menu.preview(),
        "defaults": store.Config().model_dump(
            include={
                "progress_text",
                "delivered_text",
                "held_text",
                "held_reaction",
                "show_progress",
                "remove_progress",
                "notify_held",
                "receipt",
            }
        ),
        "upload": get("upload"),
        "backups": store.snapshots(),
        "restore": get("restore"),
        "revisions": rows("SELECT * FROM revisions ORDER BY id DESC LIMIT 20"),
    }


def proposal(data):
    data = data.copy()
    for key in CONFIG_SECRETS:
        if key in data and not data[key].strip():
            data.pop(key)
    config = store.Config.model_validate({**cfg.model_dump(), **data})
    if config.fallback_base != cfg.fallback_base and not data.get("fallback_key"):
        config.fallback_key = ""
    if (config.remote_url, config.remote_user, config.remote) != (
        cfg.remote_url,
        cfg.remote_user,
        cfg.remote,
    ) and not data.get("remote_secret"):
        config.remote_secret = ""
    if config.api_base != cfg.api_base and not data.get("api_key"):
        config.api_key = ""
    return config


@api.post("/settings")
async def save_settings(request: Request, d: dict):
    accounts.limit(request, "settings", 30)
    c = proposal(d["config"])
    c.public_url = site_origin(request, c.public_url) if c.public_url.strip() else ""
    c.cf_secret = c.cf_secret.strip() or cfg.cf_secret
    c.site_key = c.site_key.strip()
    require(
        all(t.strip() for t in (c.progress_text, c.delivered_text, c.held_text)),
        "消息提示不能为空",
    )
    require(
        c.menu != "web" or (c.public_url and c.mini_enabled),
        "请先填写本站 HTTPS 域名并开启管理台",
    )
    sync = (c.menu, c.public_url, c.mini_enabled, c.auto_commands) != (
        cfg.menu,
        cfg.public_url,
        cfg.mini_enabled,
        cfg.auto_commands,
    )
    require(
        not get("owner").get("keys") or c.public_url == cfg.public_url,
        "请先移除原域名的通行密钥",
    )
    require(
        c.captcha in store.TYPES + ["random", "off", "turnstile"]
        and c.pool
        and set(c.pool) <= set(store.TYPES),
        "请选择题型",
    )
    require(
        c.captcha != "turnstile" or (c.public_url and c.site_key and c.cf_secret),
        "请先配置 HTTPS 和 Turnstile 密钥",
    )
    require(0 < c.high <= c.medium <= c.light <= 100, "阈值须满足 高 ≤ 中 ≤ 轻")
    require(
        c.level == "off"
        or (c.api_base and c.model)
        or c.keywords.strip()
        or c.campaign_filter,
        "请配置模型、关键词或开启分条引流识别",
    )
    require(
        not c.contact or c.contact.startswith("https://"), "联系方式需要 HTTPS 链接"
    )
    require(max(len(c.welcome), len(c.away)) <= 4096, "欢迎语或离线回复过长")
    if (
        c.api_base
        and c.model
        and not cfg.api_base
        and c.level == "off"
        and "level" not in d["config"]
    ):
        c.level = "light"
    c.model = c.model.strip()
    c.fallback_model = c.fallback_model.strip()
    require(not c.api_base or c.model, "请手动填写主接口模型 ID")
    require(
        not c.fallback_enabled
        or (c.api_base and c.model and c.fallback_base and c.fallback_model),
        "请填写主、备接口地址与各自的模型 ID",
    )
    require(
        c.remote == "off" or (c.remote_url and c.remote_user and c.remote_secret),
        "请填写异地备份地址和凭据",
    )
    for field in ("api_base", "fallback_base", "remote_url"):
        base = getattr(c, field)
        if base and base != getattr(cfg, field):
            try:
                await asyncio.wait_for(moderation.endpoint(base), 5)
            except (OSError, ValueError):
                raise HTTPException(400, "请使用可解析的公网 HTTPS 服务地址")
    if c.bot_name != cfg.bot_name:
        require(relay.app and relay.app.running, "请先连接机器人再更改名称")
        await relay.client().set_my_name(name=c.bot_name.strip())
    if cfg.broadcast and not c.broadcast:
        run(
            "UPDATE broadcasts SET state='cancelled' WHERE state IN ('draft','running')"
        )
    if c.cf_fallback != cfg.cf_fallback or c.captcha != cfg.captcha:
        run("DELETE FROM fallback_challenges")
        run("UPDATE user_status SET challenge_answer='',challenge_at=NULL")
    if c.prompt != cfg.prompt:
        run(
            "INSERT INTO revisions(prompt,created_at) VALUES(?,?)",
            cfg.prompt,
            bot.now(),
        )
    if (c.captcha, c.pool) != (cfg.captcha, cfg.pool):
        if c.captcha == "off":
            run(
                "UPDATE inbox SET status='queued' WHERE status='waiting' AND expires>?",
                time.time(),
            )
            run("DELETE FROM verification_attempts")
            relay.wake.set()
        run("DELETE FROM challenges")
        run(
            "UPDATE user_status SET challenge_answer='',challenge_at=NULL,verified=0 WHERE verify_exempt=0"
        )
    elif c.captcha == "turnstile" and (c.site_key, c.cf_secret, c.public_url) != (
        cfg.site_key,
        cfg.cf_secret,
        cfg.public_url,
    ):
        run("DELETE FROM challenges")
        run("UPDATE user_status SET challenge_answer='',challenge_at=NULL")
    if cfg.recall_ads and not c.recall_ads:
        run("UPDATE inbox SET body='' WHERE status='done'")
    put("config", c.model_dump())
    store.configure(c)
    if sync:
        put("synced_admin", None)
        if c.auto_commands and relay.app and relay.app.running:
            await menu.sync(relay.client())
    audit("保存设置")
    return await settings()


@api.post("/ai/{action}")
async def ai(action: str, request: Request, d: dict):
    accounts.limit(request, "ai", 12)
    c = proposal(d["config"])
    require(action in ("models", "test"))
    if d.get("fallback"):
        c = moderation.alternative(c)
    if action == "models":
        return await moderation.request(c)
    require(c.api_base and c.model, "请填写接口地址与模型 ID")
    return await moderation.metered(
        c, d["text"], "备用测试" if d.get("fallback") else "主接口测试"
    )


@api.post("/bot/{action}")
async def control(request: Request, action: str, d: dict):
    accounts.limit(request, "bot-control", 15)
    if action == "token":
        token = d["token"].strip()
        try:
            uid, _name = await relay.check_token(token)
        except ValueError:
            raise HTTPException(400, "请检查令牌格式，并确认原 Webhook 已解除")
        except TelegramError:
            raise HTTPException(400, "无法连接 Telegram，请检查令牌和网络")
        require(
            not get("bot_id") or get("bot_id") == uid,
            "请使用同一机器人的新令牌，更换机器人需独立数据卷",
        )
        put("token", token)
        put("bot_id", uid)
        relay.tickets.clear()
    elif action == "bind":
        raw = str(d.get("uid", "")).strip()
        require(
            raw.isascii() and raw.isdecimal() and len(raw) <= 16,
            "请填写 /myid 返回的纯数字 ID",
        )
        uid = int(raw)
        require(0 < uid < 2**52, "请输入有效的 Telegram ID")
        return {"ticket": await relay.issue("bind", uid)}
    elif action == "finish":
        t = relay.tickets.get(d["ticket"])
        require(
            t and t["expires"] > time.time() and t["kind"] == "bind" and t["ok"],
            "请先在 Telegram 确认绑定",
        )
        relay.tickets.clear()
        run(
            "UPDATE broadcasts SET state='cancelled' WHERE state IN ('draft','running')"
        )
        menu.remember_previous(t["uid"])
        put("synced_admin", None)
        put("admin", t["uid"])
        run("DELETE FROM sessions WHERE id<>?", accounts.current(request))
        audit("绑定管理员", t["uid"])
    elif action == "commands":
        require(
            relay.app and relay.app.running,
            "请先在机器人设置中连接机器人",
        )
        await menu.sync(relay.client())
        return await settings()
    elif action != "restart":
        raise HTTPException(404)
    await relay.restart()
    return await settings()


@api.get("/overview")
async def overview():
    counts = first("""SELECT (SELECT count(*) FROM users) contacts,
        (SELECT coalesce(sum(unread_count),0) FROM users) unread,
        (SELECT count(*) FROM inbox WHERE status='held' AND bundle IS NULL) held,
        (SELECT count(*) FROM inbox WHERE status='failed') failed,
        (SELECT count(*) FROM messages WHERE created_at>=date('now','localtime')) today""")
    events = rows(
        "SELECT event,count(*) n FROM events WHERE created_at>=date('now','localtime') GROUP BY event"
    )
    return {
        **counts,
        "events": {r["event"]: r["n"] for r in events},
        "state": relay.state,
        "name": relay.name,
        "admin": bot.ADMIN_ID,
        "logs": rows("SELECT * FROM events ORDER BY id DESC LIMIT 100"),
        "trend": rows("""SELECT substr(created_at,1,10) day,count(*) n FROM messages
        WHERE created_at>=date('now','localtime','-6 days') GROUP BY day ORDER BY day"""),
    }


CONTACT_SQL = """SELECT u.*,s.blocked,s.verify_exempt,s.verify_interval_minutes,s.verified_at,v.locked_until,v.failed_attempts,
    c.note,c.tag,c.pinned,c.trusted,c.muted_until,c.strikes,m.text preview,m.kind,m.created_at last_time
    FROM users u LEFT JOIN contacts c USING(user_id) LEFT JOIN user_status s USING(user_id)
    LEFT JOIN verification_attempts v USING(user_id)
    LEFT JOIN messages m ON m.id=(SELECT max(id) FROM messages WHERE user_id=u.user_id AND delivery_status!='held' AND retracted_at IS NULL)"""


@api.get("/users")
async def users(q: str = "", offset: int = 0, view: str = "all", tag: str = ""):
    filters = {
        "all": "1",
        "unread": "u.unread_count>0",
        "pinned": "c.pinned=1",
        "blocked": "s.blocked=1",
        "trusted": "c.trusted=1",
        "muted": "c.muted_until>unixepoch()",
        "exempt": "s.verify_exempt=1",
    }
    require(view in filters)
    return rows(
        CONTACT_SQL
        + " WHERE "
        + filters[view]
        + """
    AND (?='' OR c.tag=?) AND (u.user_id||' '||coalesce(u.username,'')||' '||coalesce(u.first_name,'')||' '||coalesce(u.last_name,'')||' '||coalesce(c.note,'')||' '||coalesce(c.tag,'')) LIKE ?
    ORDER BY coalesce(c.pinned,0) DESC,coalesce(m.created_at,u.updated_at) DESC,u.user_id LIMIT 100 OFFSET ?""",
        tag,
        tag,
        "%" + q + "%",
        offset,
    )


@api.get("/users/{uid}")
async def contact(uid: int):
    user = first(CONTACT_SQL + " WHERE u.user_id=?", uid)
    require(user, "联系人不存在", 404)
    return {
        **user,
        "verification": menu.verification(uid),
        "counts": first(
            """SELECT (SELECT count(*) FROM messages WHERE user_id=?) messages,
        count(*) held,count(*) FILTER(WHERE action='标记误判') mistakes FROM reviews WHERE uid=?""",
            uid,
            uid,
        ),
        "recent": rows(
            "SELECT direction,text,kind,created_at FROM messages WHERE user_id=? AND delivery_status!='held' AND retracted_at IS NULL ORDER BY id DESC LIMIT 8",
            uid,
        ),
        "reviews": rows(
            "SELECT * FROM reviews WHERE uid=? ORDER BY created_at DESC LIMIT 20", uid
        ),
        "events": rows(
            "SELECT event,created_at FROM events WHERE detail=? ORDER BY id DESC LIMIT 20",
            str(uid),
        ),
    }


avatar_slots = asyncio.Semaphore(3)


@api.get("/avatar/{uid}")
async def avatar(uid: int):
    require(first("SELECT 1 FROM users WHERE user_id=?", uid), "联系人不存在", 404)
    if relay.app and relay.app.running:
        async with avatar_slots:
            tg = relay.client()
            photos = await tg.get_user_profile_photos(uid, limit=1)
            if photos.photos:
                file = await tg.get_file(photos.photos[0][0].file_id)
                if (file.file_size or 0) <= 1024 * 1024:
                    return Response(
                        bytes(await file.download_as_bytearray()),
                        media_type="image/jpeg",
                    )
    return Response(status_code=204)


@api.post("/users/{uid}")
async def edit(uid: int, d: dict):
    require(first("SELECT 1 FROM users WHERE user_id=?", uid))
    run("INSERT OR IGNORE INTO contacts(user_id) VALUES(?)", uid)
    for field in ("note", "tag", "pinned", "trusted"):
        if field in d:
            value = (
                str(d[field])[:250] if field in ("note", "tag") else int(bool(d[field]))
            )
            run(f"UPDATE contacts SET {field}=? WHERE user_id=?", value, uid)
    if "trusted" in d:
        audit("加入白名单" if d["trusted"] else "移出白名单", uid)
    if "blocked" in d:
        audit("屏蔽用户" if d["blocked"] else "解除屏蔽", uid)
        bot.set_blocked(uid, bool(d["blocked"]))
    if "verify_exempt" in d and bool(d["verify_exempt"]) != bool(
        (first("SELECT verify_exempt FROM user_status WHERE user_id=?", uid) or {}).get(
            "verify_exempt"
        )
    ):
        bot.set_verify_exempt(uid, bool(d["verify_exempt"]))
        if d["verify_exempt"]:
            relay.verified(uid)
        else:
            bot.force_reverify(uid)
    if "interval" in d:
        if d["interval"] in ("", None):
            run(
                "UPDATE user_status SET verify_interval_minutes=NULL WHERE user_id=?",
                uid,
            )
        else:
            bot.set_user_verify_interval_minutes(uid, int(d["interval"]))
    if d.get("reverify"):
        bot.set_verify_exempt(uid, False)
        bot.force_reverify(uid)
        run("DELETE FROM challenges WHERE uid=?", uid)
        audit("要求重新验证", uid)
    if d.get("unmute"):
        run("UPDATE contacts SET muted_until=0,strikes=0 WHERE user_id=?", uid)
        audit("解除禁言", uid)
    if d.get("unlock"):
        bot.reset_verification_failures(uid)
        audit("解除验证锁定", uid)
    if d.get("read"):
        bot.mark_read(uid)
    else:
        audit("联系人设置", uid)
    return {"ok": True}


@api.get("/messages/{uid}")
async def history(uid: int, before: int = 2**62):
    return rows(
        """SELECT m.*,EXISTS(SELECT 1 FROM inbox i WHERE i.uid=m.user_id AND i.message_id=m.id AND i.status='failed') retry
        FROM messages m WHERE user_id=? AND delivery_status!='held' AND retracted_at IS NULL AND id<? ORDER BY id DESC LIMIT 100""",
        uid,
        before,
    )[::-1]


@api.post("/send/{uid}")
async def send(uid: int, request: Request):
    require(
        first("SELECT 1 FROM users WHERE user_id=?", uid) and not bot.is_blocked(uid),
        "联系人不存在或已被屏蔽",
    )
    tg = relay.client()
    admin = bot.ADMIN_ID
    async with request.form(max_files=1, max_fields=4) as form:
        text = str(form.get("text", "")).strip()
        file = form.get("file")
        reply = None
        if form.get("reply"):
            ref = first(
                "SELECT user_message_id FROM messages WHERE user_id=? AND delivery_status!='held' AND retracted_at IS NULL AND id=?",
                uid,
                int(form["reply"]),
            )
            require(ref and ref["user_message_id"], "引用失效")
            reply = ReplyParameters(
                message_id=ref["user_message_id"], allow_sending_without_reply=True
            )
        if file:
            require(
                file.size <= 20 * 1024 * 1024 and len(text) <= 1024,
                "文件最多 20 MB，说明最多 1024 字",
            )
            fn = (
                tg.send_photo
                if file.content_type in ("image/jpeg", "image/png")
                else tg.send_document
            )
            sent = await fn(
                uid,
                await file.read(),
                filename=file.filename,
                caption=text,
                reply_parameters=reply,
            )
        else:
            require(text and len(text) <= 4096, "请输入消息，最长 4096 字")
            sent = await tg.send_message(uid, text, reply_parameters=reply)
    row = bot.save_message(
        uid,
        "admin",
        bot.message_kind(sent),
        text,
        bot.file_id_for(sent),
        user_message_id=sent.message_id,
    )
    run(
        "UPDATE messages SET delivery_status='delivered',delivered_count=1,admin_chat_id=? WHERE id=?",
        admin,
        row,
    )
    bot.mark_read(uid)
    if cfg.auto_trust and not menu.trusted(uid):
        menu.trust(uid, True)
    copy = await relay.quiet(tg.copy_message, admin, uid, sent.message_id)
    if copy and await bot.attach_admin_message(tg, row, admin, copy.message_id):
        bot.save_admin_message_map(admin, copy.message_id, uid)
    return {"id": row}


@api.post("/retract/{mid}")
async def retract(mid: int):
    clean = await bot.retract_reply(relay.client(), mid)
    require(clean is not None, "消息不可用或已撤回")
    return {"ok": True, "clean": clean}


@api.get("/media/{mid}")
async def media(mid: int):
    item = first(
        "SELECT file_id,kind FROM messages WHERE id=? AND delivery_status!='held' AND retracted_at IS NULL",
        mid,
    )
    require(item and item["file_id"])
    file = await relay.client().get_file(item["file_id"])
    require((file.file_size or 0) <= 20 * 1024 * 1024)
    mime = {
        "photo": "image/jpeg",
        "voice": "audio/ogg",
        "audio": "audio/mpeg",
        "video": "video/mp4",
        "sticker": "image/webp",
    }.get(item["kind"], "application/octet-stream")
    return Response(bytes(await file.download_as_bytearray()), media_type=mime)


@api.get("/photo/{uid}/{mid}")
async def held_photo(uid: int, mid: int):
    item = first(
        "SELECT body FROM inbox WHERE uid=? AND mid=? AND status IN ('held','failed')",
        uid,
        mid,
    )
    require(item, "已处理", 404)
    picture = json.loads(item["body"])["photo"][-1]
    file = await relay.client().get_file(picture["file_id"])
    require((file.file_size or 0) <= 8 * 1024**2)
    return Response(bytes(await file.download_as_bytearray()), media_type="image/jpeg")


@api.get("/queue")
async def queue(offset: int = 0):
    items = rows(
        """SELECT i.*,u.first_name,u.last_name,u.username,c.note,c.tag FROM inbox i LEFT JOIN users u ON u.user_id=i.uid
        LEFT JOIN contacts c ON c.user_id=i.uid WHERE status IN ('held','failed') AND i.bundle IS NULL ORDER BY i.created_at DESC LIMIT 100 OFFSET ?""",
        offset,
    )
    for item in items:
        msg = json.loads(item.pop("body"))
        item["kind"] = (
            bot.message_kind(bot.Message.de_json(msg, None))
            if "chat" in msg
            else "text"
        )
        group = [msg] + [
            json.loads(row["body"])
            for row in rows(
                "SELECT body FROM inbox WHERE uid=? AND bundle=? ORDER BY rowid",
                item["uid"],
                item["mid"],
            )
        ]
        group.sort(key=lambda m: m.get("message_id", 0))
        item["size"] = len(group)
        item["photo"] = next(
            (p.get("message_id") for p in group if p.get("photo")), None
        )
        item["text"] = "\n".join(
            (
                moderation.enrich(bot.Message.de_json(p, None))
                if "chat" in p
                else p.get("text")
            )
            or "[媒体消息]"
            for p in group
        )
    return items


@api.post("/queue/{uid}/{mid}/{action}")
async def review(uid: int, mid: int, action: str):
    actions = {
        "release": "放行补发",
        "mistake": "标记误判",
        "whitelist": "白名单放行",
        "delete": "删除隔离",
        "block": "屏蔽用户",
    }
    require(action in actions)
    remove = action in ("delete", "block")
    require(remove or not bot.is_blocked(uid), "请先解除屏蔽")
    sql = (
        "DELETE FROM inbox"
        if remove
        else "UPDATE inbox SET status='approved',manual=1,retry_at=0"
    )
    with bot.db() as db:
        require(
            db.execute(
                sql
                + " WHERE uid=? AND mid=? AND bundle IS NULL AND status IN ('held','failed')",
                (uid, mid),
            ).rowcount,
            "该消息已处理",
            409,
        )
        if remove:
            db.execute(
                "DELETE FROM messages WHERE delivery_status='held' AND id IN (SELECT message_id FROM inbox WHERE uid=? AND bundle=?)",
                (uid, mid),
            )
        db.execute(
            (
                "DELETE FROM inbox"
                if remove
                else "UPDATE inbox SET status='approved',bundle=NULL,retry_at=0,manual=1"
            )
            + " WHERE uid=? AND bundle=? AND status='held'",
            (uid, mid),
        )
        db.execute(
            "UPDATE reviews SET action=? WHERE uid=? AND mid=? AND action='待复核'",
            (actions[action], uid, mid),
        )
        if not remove:
            db.execute("UPDATE contacts SET strikes=0 WHERE user_id=?", (uid,))
        if action == "mistake":
            db.execute(
                "UPDATE reviews SET fingerprint='' WHERE fingerprint=(SELECT fingerprint FROM reviews WHERE uid=? AND mid=?) AND fingerprint!=''",
                (uid, mid),
            )
        if action == "whitelist":
            db.execute(
                "INSERT INTO contacts(user_id,trusted) VALUES(?,1) ON CONFLICT(user_id) DO UPDATE SET trusted=1",
                (uid,),
            )
    if action == "block":
        bot.set_blocked(uid, True)
    audit(actions[action], uid)
    relay.wake.set()
    return {"ok": True}


@api.get("/report")
async def report(days: int = 7):
    require(days in (1, 7, 30))
    return operations.stats(days)


@api.get("/operations")
async def status_operations():
    host = get("host") or {}
    return {
        "version": operations.VERSION,
        "release": get("release"),
        "jobs": operations.jobs(),
        "upload": get("upload"),
        "rollback": host.get("previous")
        if host.get("seen", 0) > time.time() - 90
        else None,
        "history": get("versions", []),
        "pending": bool((get("rollback") or {}).get("expires", 0) > time.time()),
    }


@api.post("/operations/{action}")
async def operation(action: str, request: Request, d: dict):
    accounts.limit(request, "operations", 12)
    if action == "check":
        return await operations.diagnose()
    if action == "release":
        try:
            return await operations.release()
        except operations.FAILURES:
            raise HTTPException(502, "GitHub 暂无可读的稳定版本或网络异常")
    if action == "draft":
        try:
            return operations.draft(d["body"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    if action in ("cancel", "confirm"):
        require(operations.act(d["id"], action), "群发已失效或关闭")
    elif action == "rollback":
        target = (await status_operations())["rollback"]
        require(
            target and d.get("target") == target and not get("restore"),
            "回滚助手不在线或目标已变更",
        )
        put("rollback", {"expires": time.time() + 90, "target": target})
        audit("请求回滚", target)
    elif action == "export":
        audit("导出聊天记录")
        return StreamingResponse(
            operations.export(d.get("uid")),
            media_type="application/octet-stream",
            headers={"Content-Disposition": "attachment; filename=relay.jsonl"},
        )
    else:
        raise HTTPException(404)
    return {"ok": True}


@api.get("/tags")
async def tags():
    return [
        r["tag"]
        for r in rows(
            "SELECT DISTINCT tag FROM contacts WHERE tag!='' ORDER BY tag LIMIT 500"
        )
    ]


@api.post("/bulk")
async def bulk(d: dict):
    ids = d["ids"]
    require(
        isinstance(ids, list)
        and 0 < len(ids) <= 100
        and all(type(i) is int for i in ids)
    )
    field = d["field"]
    require(field in ("blocked", "trusted", "tag", "pinned", "verify_exempt", "unmute"))
    for uid in set(ids):
        require(first("SELECT 1 FROM users WHERE user_id=?", uid), "联系人不存在")
    for uid in set(ids):
        await edit(uid, {field: d["value"]})
    return {"ok": True}


@api.get("/search/{uid}")
async def search_messages(uid: int, q: str):
    require(0 < len(q.strip()) <= 250)
    return rows(
        "SELECT * FROM messages WHERE user_id=? AND delivery_status!='held' AND retracted_at IS NULL AND instr(lower(text),lower(?))>0 ORDER BY id DESC LIMIT 100",
        uid,
        q,
    )[::-1]


@api.post("/backup")
async def backup(request: Request):
    accounts.limit(request, "data-operations", 15)
    path = await operations.snapshot()
    return FileResponse(path, filename=path.name, media_type="application/octet-stream")


@api.post("/restore")
async def plan_restore(request: Request, d: dict):
    accounts.limit(request, "data-operations", 15)
    name = d.get("name")
    if name:
        require(name in store.snapshots(), "备份不存在")
    put("restore", name)
    audit("安排恢复" if name else "取消恢复", name or "")
    return await settings()


@api.post("/cleanup")
async def clean(request: Request, d: dict):
    accounts.limit(request, "data-operations", 15)
    days = bot.parse_cleanup_scope(d["days"])
    audit("清理历史", d["days"])
    return {"deleted": await asyncio.to_thread(bot.clear_message_history, days)}


@app.websocket(prefix + "/live")
async def live(ws: WebSocket):
    if not origin_ok(ws) or not accounts.authenticated(ws):
        return await ws.close(code=1008)
    await ws.accept()
    try:
        with bot.db() as conn:
            last = None
            while accounts.authenticated(ws):
                version = conn.execute("PRAGMA data_version").fetchone()[0]
                if last != version:
                    await ws.send_json({"changed": True})
                    last = version
                try:
                    if (await asyncio.wait_for(ws.receive(), 1))[
                        "type"
                    ] == "websocket.disconnect":
                        break
                except TimeoutError:
                    pass
            else:
                await ws.close(code=1008)
    except (WebSocketDisconnect, RuntimeError):
        pass


app.include_router(api)
dist = Path(__file__).resolve().parents[1] / "web" / "dist"
app.mount(
    "/assets", StaticFiles(directory=dist / "assets", check_dir=False), name="assets"
)


@app.get("/")
@app.get("/verify")
@app.get("/mini")
async def home():
    return FileResponse(dist / "index.html")
