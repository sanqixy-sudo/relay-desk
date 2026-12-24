"""Administrator operations shared by Telegram and the authenticated web API."""

import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import UTC, datetime
from urllib.parse import quote, unquote

import httpx
from telegram.error import RetryAfter, TelegramError

import bot
import moderation
import store
from store import audit, cfg, first, put, rows, run

VERSION = "2.2.1"
REPO = "sanqixy-sudo/relay-desk"
FAILURES = (
    ValueError,
    OSError,
    TelegramError,
    httpx.HTTPError,
    httpx.InvalidURL,
    KeyError,
    TypeError,
    IndexError,
)


def stats(days):
    delta = f"-{days - 1} days"
    return {
        "trend": rows(
            """SELECT substr(created_at,1,10) day,count(*) n FROM messages
        WHERE created_at>=date('now','localtime',?) GROUP BY day ORDER BY day""",
            delta,
        ),
        "ads": rows(
            """SELECT category,count(*) n FROM reviews WHERE created_at>=date('now','localtime',?) AND category!='待人工审核' GROUP BY category ORDER BY n DESC LIMIT 12""",
            delta,
        ),
        "usage": rows(
            """SELECT substr(created_at,1,10) day,provider,count(*) calls,sum(1-ok) faults,
        sum(input) input,sum(output) output,sum(cost) cost,sum(cost IS NULL) unknown
        FROM ai_usage WHERE created_at>=date('now','localtime',?) GROUP BY day,provider ORDER BY day DESC""",
            delta,
        ),
        "verification": rows(
            """SELECT event,count(*) n FROM events WHERE event IN ('验证通过','验证失败','CF 切换本地验证','触发限流','自动禁言','自动屏蔽') AND created_at>=date('now','localtime',?) GROUP BY event""",
            delta,
        ),
        "retry": first(
            "SELECT count(*) n FROM inbox WHERE status='queued' AND tries>0 AND retry_at>?",
            time.time(),
        )["n"],
    }


def export(uid=None):
    sql = "SELECT user_id,direction,kind,CASE WHEN retracted_at IS NULL THEN text ELSE '[已撤回]' END text,delivery_status,created_at FROM messages WHERE delivery_status!='held'"
    args = ()
    if uid is not None:
        sql += " AND user_id=?"
        args = (uid,)
    with bot.db() as db:
        for row in db.execute(sql + " ORDER BY id", args):
            yield (json.dumps(dict(row), ensure_ascii=False) + "\n").encode()


def draft(body):
    if not cfg.broadcast or not bot.ADMIN_ID or not 0 < len(body.strip()) <= 4096:
        raise ValueError("请开启群发并填写 1 至 4096 字")
    job = secrets.token_hex(10)
    with bot.db() as db:
        db.execute(
            "INSERT INTO broadcasts VALUES(?,?,?,?,?,'draft')",
            (job, body.strip(), bot.now(), time.time() + 120, bot.ADMIN_ID),
        )
        count = db.execute(
            """INSERT INTO recipients(job,uid)
            SELECT ?,u.user_id FROM users u LEFT JOIN user_status s USING(user_id)
            WHERE coalesce(s.blocked,0)=0 AND u.user_id!=?""",
            (job, bot.ADMIN_ID),
        ).rowcount
        if not count:
            raise ValueError("暂无可发送的联系人")
    return {"id": job, "count": count, "body": body.strip()}


def act(job, action):
    if action == "confirm" and cfg.broadcast:
        changed = run(
            "UPDATE broadcasts SET state='running' WHERE id=? AND owner=? AND state='draft' AND expires>?",
            job,
            bot.ADMIN_ID,
            time.time(),
        )
    elif action == "cancel":
        changed = run(
            "UPDATE broadcasts SET state='cancelled' WHERE id=? AND owner=? AND state IN ('draft','running')",
            job,
            bot.ADMIN_ID,
        )
    else:
        return False
    if changed:
        audit("确认群发" if action == "confirm" else "停止群发", job)
    return bool(changed)


def jobs():
    return rows(
        """SELECT b.id,b.created_at,b.state,count(*) total,sum(r.state='sent') sent,
        sum(r.state IN ('failed','unknown','skipped')) failed FROM broadcasts b JOIN recipients r ON b.id=r.job
        WHERE b.owner=? AND b.state!='draft' GROUP BY b.id ORDER BY b.created_at DESC LIMIT 10""",
        bot.ADMIN_ID,
    )


async def dispatch():
    while True:
        desk = bot.desk
        job = (
            first(
                "SELECT * FROM broadcasts WHERE state='running' AND owner=? ORDER BY created_at LIMIT 1",
                bot.ADMIN_ID,
            )
            if cfg.broadcast and desk and desk.app and desk.app.running
            else None
        )
        if not job:
            await asyncio.sleep(1)
            continue
        key = job["id"]
        recipient = first(
            "SELECT uid FROM recipients WHERE job=? AND state='pending' LIMIT 1", key
        )
        if not recipient:
            run("UPDATE broadcasts SET state='done' WHERE id=?", key)
            audit("群发完成", key)
            continue
        uid = recipient["uid"]
        if not run(
            "UPDATE recipients SET state='sending' WHERE uid=? AND job=? AND state='pending'",
            uid,
            key,
        ):
            continue
        state = "skipped"
        if not bot.is_blocked(uid) and uid != bot.ADMIN_ID:
            try:
                await desk.client().send_message(uid, job["body"])
                state = "sent"
            except RetryAfter as error:
                state = "pending"
                await asyncio.sleep(int(error.retry_after) + 1)
            except TelegramError:
                state = "failed"
        run("UPDATE recipients SET state=? WHERE job=? AND uid=?", state, key, uid)
        await asyncio.sleep(1 / cfg.broadcast_rate)


def sign_s3(address, payload, now):
    """Sign a PUT to an S3-compatible bucket URL (no query or redirects)."""
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    day = stamp[:8]
    headers = {
        "host": address.netloc.decode(),
        "x-amz-content-sha256": hashlib.sha256(payload).hexdigest(),
        "x-amz-date": stamp,
    }
    names = ";".join(sorted(headers))
    canonical = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
    path = quote(unquote(address.path), safe="/-_.~")
    request = f"PUT\n{path}\n\n{canonical}\n{names}\n{headers['x-amz-content-sha256']}"
    parts = [day, cfg.region, "s3", "aws4_request"]
    scope = "/".join(parts)
    source = (
        f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n"
        + hashlib.sha256(request.encode()).hexdigest()
    )
    key = ("AWS4" + cfg.remote_secret).encode()
    for part in parts:
        key = hmac.digest(key, part.encode(), "sha256")
    signature = hmac.digest(key, source.encode(), "sha256").hex()
    headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={cfg.remote_user}/{scope}, SignedHeaders={names}, Signature={signature}"
    )
    return headers


async def upload(path):
    if cfg.remote == "off":
        return
    if path.stat().st_size > 128 * 1024**2:
        raise ValueError("远端快照上限 128 MiB")
    payload = await asyncio.to_thread(lambda: store.cipher.encrypt(path.read_bytes()))
    dest = httpx.URL(cfg.remote_url.rstrip("/") + "/" + path.name + ".fernet")
    if cfg.remote == "s3":
        headers = sign_s3(dest, payload, datetime.now(UTC))
    else:
        basic = base64.b64encode(
            (cfg.remote_user + ":" + cfg.remote_secret).encode()
        ).decode()
        headers = {"Host": dest.netloc.decode(), "Authorization": "Basic " + basic}
    async with asyncio.timeout(90):
        endpoint, url = await moderation.endpoint(str(dest))
        async with (
            httpx.AsyncClient(timeout=60, trust_env=False) as client,
            client.stream(
                "PUT",
                endpoint,
                headers=headers,
                content=payload,
                extensions={"sni_hostname": url.hostname},
            ) as response,
        ):
            response.raise_for_status()


async def snapshot():
    path = await asyncio.to_thread(store.backup)
    if cfg.remote != "off":
        try:
            await upload(path)
        except FAILURES:
            audit("异地备份失败")
            bot.desk.alert("异地备份失败")
            put("upload", {"ok": False, "time": bot.now()})
        else:
            put("upload", {"ok": True, "time": bot.now()})
            audit("异地备份成功")
    return path


async def release():
    async with httpx.AsyncClient(timeout=8) as client:
        r = await client.get(f"https://api.github.com/repos/{REPO}/releases/latest")
        r.raise_for_status()
        tag = r.json()["tag_name"]
        if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
            raise ValueError("无稳定版本")
        result = {
            "tag": tag,
            "time": bot.now(),
            "new": tuple(map(int, tag[1:].split(".")))
            > tuple(map(int, VERSION.split("."))),
            "url": f"https://github.com/{REPO}/releases/tag/{tag}",
        }
        put("release", result)
        return result


async def check(name, fn):
    started = time.monotonic()
    try:
        async with asyncio.timeout(35):
            await fn()
        ok = True
    except FAILURES:
        ok = False
    return {"name": name, "ok": ok, "ms": round((time.monotonic() - started) * 1000)}


async def diagnose(ping=False):
    async def ai(c):
        await moderation.metered(c, "你好，接口连通性测试", "诊断")

    async def database():
        if first("PRAGMA quick_check")["quick_check"] != "ok":
            raise ValueError()

    async def domain():
        endpoint, url = await moderation.endpoint(cfg.public_url + "/health")
        async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
            response = await client.get(
                endpoint,
                headers={"Host": url.netloc},
                extensions={"sni_hostname": url.hostname},
            )
            response.raise_for_status()
            if response.json()["ok"] is not True:
                raise ValueError()

    async def cf():
        result = await bot.desk.siteverify(cfg.cf_secret, "invalid-probe")
        if "invalid-input-response" not in result.get("error-codes", []):
            raise ValueError()

    tasks = {
        "Telegram": lambda: bot.desk.client().get_me(),
        "AI 主接口": lambda: ai(cfg) if cfg.api_base and cfg.model else None,
    }
    if cfg.fallback_enabled:
        tasks["AI 备用接口"] = lambda: ai(moderation.alternative(cfg))
    if not ping:
        tasks.update(
            {
                "数据库": database,
                "域名与 HTTPS": domain,
                "CF 服务端（完整测试请到人机验证）": cf,
            }
        )
    missing = {
        "AI 主接口": not (cfg.api_base and cfg.model),
        "域名与 HTTPS": not cfg.public_url,
        "CF 服务端（完整测试请到人机验证）": not cfg.cf_secret,
    }
    return list(
        await asyncio.gather(
            *(check(n, fn) for n, fn in tasks.items() if not missing.get(n))
        )
    ) + [{"name": n, "ok": None} for n in tasks if missing.get(n)]


async def notices():
    while True:
        if bot.desk and bot.desk.app and bot.desk.app.running and bot.ADMIN_ID:
            for row in rows("SELECT kind FROM notices WHERE sent=0"):
                kind = row["kind"]
                if (
                    cfg.alerts
                    and (kind != "异常登录尝试" or cfg.login_alert)
                    and not await bot.desk.quiet(
                        bot.desk.client().send_message,
                        bot.ADMIN_ID,
                        f"⚠️ Relay Desk · {kind}\n请检查管理台运行日志。",
                    )
                ):
                    break
                run("UPDATE notices SET sent=1 WHERE kind=?", kind)
        await asyncio.sleep(15)
