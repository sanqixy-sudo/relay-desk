"""Owner authentication, independent of the Telegram bot lifecycle."""

import hmac
import json
import secrets
import time
from collections import defaultdict, deque
from urllib.parse import parse_qsl, urlsplit

import pyotp
import webauthn as wa
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    UserVerificationRequirement,
)

import bot
import relay
from store import audit, cfg, digest, first, get, put, rows, run

router = APIRouter()
hasher = PasswordHasher()
attempts = defaultdict(deque)
challenges = {}


def require(ok, reason="操作无效", code=400):
    if not ok:
        raise HTTPException(code, reason)


def limit(req, key, n=8):
    now = time.time()
    if len(attempts) > 3000:
        for k, v in list(attempts.items()):
            if not v or v[-1] < now - 60:
                del attempts[k]
    for bucket, maximum in [((key, req.client.host), n), ((key, None), n * 10)]:
        log = attempts[bucket]
        while log and log[0] < now - 60:
            log.popleft()
        require(len(log) < maximum, "操作过于频繁，请一分钟后重试", 429)
        log.append(now)


def current(req):
    return digest(req.cookies.get("desk", ""))


def authenticated(req):
    return bool(
        first(
            "SELECT 1 FROM sessions WHERE id=? AND expires>?", current(req), time.time()
        )
    )


def private(req: Request):
    require(authenticated(req), "登录已失效", 401)


def password(owner, pw):
    try:
        return bool(owner and hasher.verify(owner["hash"], pw))
    except VerificationError:
        return False


def sensitive(req, data):
    private(req)
    limit(req, "reauth", 15)
    require(
        password(get("owner"), data.get("password", "")),
        "请重新输入正确的管理员密码",
        403,
    )


def second(owner, otp):
    if not owner.get("totp"):
        return
    code = str(otp).strip()
    recovery = digest(code)
    if recovery in owner["codes"]:
        owner["codes"].remove(recovery)
    else:
        slot = int(time.time()) // 30
        valid = (
            code.isdigit()
            and pyotp.TOTP(owner["totp"]).verify(code)
            and slot > owner.get("last", -1)
        )
        if not valid and cfg.login_alert:
            relay.alert("异常登录尝试")
        require(
            valid,
            "动态码无效或已使用",
            403,
        )
        owner["last"] = slot
    put("owner", owner)


def session(req, res, method):
    token = secrets.token_urlsafe(32)
    ip = req.client.host
    run(
        "INSERT INTO sessions VALUES(?,?,?,?)",
        digest(token),
        req.headers.get("user-agent", "")[:160],
        ip,
        int(time.time()) + 86400 * 7,
    )
    res.set_cookie(
        "desk",
        token,
        httponly=True,
        secure=req.url.scheme == "https"
        or bool(cfg.public_url)
        or req.headers.get("origin", "").startswith("https://"),
        samesite="none" if method == "Mini App" else "strict",
        max_age=86400 * 7,
    )
    if method == "Mini App":
        res.headers["set-cookie"] += "; Partitioned"
    audit("登录成功", f"{method} · {ip}")
    return {"ok": True}


@router.get("/status")
async def status(request: Request):
    owner = get("owner", {})
    return {
        "initialized": bool(owner),
        "logged": authenticated(request),
        "totp": bool(owner.get("totp")),
        "telegram": bool(bot.ADMIN_ID and relay.app and relay.app.running),
        "passkey": bool(owner.get("keys")),
        "site_key": cfg.site_key if cfg.captcha == "turnstile" else "",
    }


@router.post("/setup")
async def setup(request: Request, response: Response, d: dict):
    limit(request, "install")
    require(not get("owner"), "已初始化", 409)
    hashed, expires = get("install", ["", 0])
    require(
        expires > time.time()
        and hmac.compare_digest(hashed, digest(d["code"].strip())),
        "安装码无效或已过期",
    )
    require(
        1 <= len(d["name"].strip()) <= 64 and 12 <= len(d["password"]) <= 256,
        "账号必填，密码至少 12 位",
    )
    put("owner", {"name": d["name"].strip(), "hash": hasher.hash(d["password"])})
    put("install", None)
    return session(request, response, "首次安装")


@router.post("/login")
async def login(request: Request, response: Response, d: dict):
    limit(request, "login")
    owner = get("owner")
    if not owner or d["name"] != owner["name"] or not password(owner, d["password"]):
        audit("登录失败", request.client.host)
        if cfg.login_alert:
            relay.alert("异常登录尝试")
        raise HTTPException(403, "账号或密码不正确")
    second(owner, d.get("otp"))
    return session(request, response, "密码")


@router.post("/mini")
async def mini(request: Request, response: Response, d: dict):
    limit(request, "mini", 12)
    owner = get("owner")
    require(
        owner
        and cfg.mini_enabled
        and cfg.public_url
        and bot.ADMIN_ID
        and bot.ADMIN_ID == get("admin"),
        "管理员入口未开启",
        403,
    )
    raw = d.get("initData", "")
    try:
        uid = relay.identity(raw)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise HTTPException(403, "身份无效或已过期，请重新发送 /web")
    require(uid == bot.ADMIN_ID, "仅绑定的管理员可访问", 403)
    signature = dict(parse_qsl(raw))["hash"]
    if authenticated(request):
        run(
            "INSERT OR IGNORE INTO mini_logins VALUES(?,?)",
            signature,
            time.time() + 300,
        )
        return {"ok": True}
    require(
        not first("SELECT 1 FROM mini_logins WHERE signature=?", signature),
        "链接已使用，请重新发送 /web",
        403,
    )
    if owner.get("totp") and not d.get("otp"):
        return {"need_otp": True}
    second(owner, d.get("otp"))
    require(
        run(
            "INSERT OR IGNORE INTO mini_logins VALUES(?,?)",
            signature,
            time.time() + 300,
        ),
        "请重新打开管理台",
        403,
    )
    return session(request, response, "Mini App")


@router.post("/logout")
async def logout(request: Request, response: Response):
    run("DELETE FROM sessions WHERE id=?", current(request))
    response.delete_cookie("desk")
    return {"ok": True}


@router.post("/telegram")
async def telegram(request: Request, response: Response, d: dict):
    require(bot.ADMIN_ID and get("owner"), "尚未绑定")
    if not d.get("ticket"):
        limit(request, "tg", 3)
        return {"ticket": await relay.issue("login", bot.ADMIN_ID)}
    limit(request, "tg_poll", 90)
    key = d["ticket"]
    t = relay.tickets.get(key)
    require(
        t
        and t["kind"] == "login"
        and t["uid"] == bot.ADMIN_ID
        and t["expires"] > time.time(),
        "登录已过期",
    )
    if not t["ok"]:
        return {"pending": True}
    relay.tickets.pop(key)
    second(get("owner"), d.get("otp"))
    return session(request, response, "Telegram")


@router.get("/account")
async def account(request: Request):
    private(request)
    owner = get("owner")
    return {
        "name": owner["name"],
        "totp": bool(owner.get("totp")),
        "keys": list(owner.get("keys", {})),
        "sessions": [
            dict(r, current=r["id"] == current(request))
            for r in rows("SELECT * FROM sessions WHERE expires>?", time.time())
        ],
    }


@router.post("/account/{action}")
async def update(request: Request, action: str, d: dict):
    sensitive(request, d)
    owner = get("owner")
    if action == "begin":
        require(not owner.get("totp"))
        secret = pyotp.random_base32()
        put("enroll", [secret, time.time() + 300, current(request)])
        return {
            "secret": secret,
            "uri": pyotp.TOTP(secret).provisioning_uri(
                owner["name"], issuer_name="Relay Desk"
            ),
        }
    if action == "enable":
        secret, expires, sid = get("enroll") or ["", 0, ""]
        require(
            not owner.get("totp")
            and expires > time.time()
            and sid == current(request)
            and pyotp.TOTP(secret).verify(str(d["otp"])),
            "动态码无效",
        )
        codes = [secrets.token_hex(8) for _ in range(8)]
        owner.update(totp=secret, codes=[digest(c) for c in codes])
        put("enroll", None)
    elif action == "disable":
        second(owner, d["otp"])
        for key in ("totp", "last", "codes"):
            owner.pop(key, None)
    elif action == "password":
        require(12 <= len(d["new"]) <= 256, "密码至少 12 位")
        owner["hash"] = hasher.hash(d["new"])
    elif action == "remove":
        owner["keys"].pop(d["key"], None)
    elif action == "revoke":
        run("DELETE FROM sessions WHERE id=?", d["id"])
    else:
        raise HTTPException(404)
    if action != "revoke":
        run("DELETE FROM sessions WHERE id<>?", current(request))
        put("owner", owner)
    audit("安全设置", action)
    return {"codes": codes if action == "enable" else []}


@router.post("/passkey/{mode}")
async def passkey(request: Request, response: Response, mode: str, d: dict):
    limit(request, "webauthn", 20)
    owner = get("owner")
    require(
        owner and cfg.public_url and mode in ("add", "login"), "请先配置 HTTPS 公网地址"
    )
    rp = urlsplit(cfg.public_url).hostname
    add = mode == "add"
    if add:
        sensitive(request, d)
    keys = owner.setdefault("keys", {})
    if not d.get("credential"):
        allowed = [
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(k)) for k in keys
        ]
        required = UserVerificationRequirement.REQUIRED
        if add:
            options = wa.generate_registration_options(
                rp_id=rp,
                rp_name="Relay Desk",
                user_name=owner["name"],
                user_id=b"owner",
                exclude_credentials=allowed,
                authenticator_selection=AuthenticatorSelectionCriteria(
                    user_verification=required
                ),
            )
        else:
            require(keys, "未注册通行密钥")
            options = wa.generate_authentication_options(
                rp_id=rp, allow_credentials=allowed, user_verification=required
            )
        key = secrets.token_urlsafe(24)
        for old, entry in list(challenges.items()):
            if entry[0] < time.time():
                challenges.pop(old, None)
        challenges[key] = (time.time() + 120, mode, current(request), options.challenge)
        return {"ticket": key, "options": json.loads(wa.options_to_json(options))}
    expires, kind, sid, challenge = challenges.pop(d["ticket"], (0, "", "", None))
    require(
        expires > time.time() and mode == kind and sid == current(request), "验证已过期"
    )
    cred = d["credential"]
    args = {
        "credential": cred,
        "expected_challenge": challenge,
        "expected_rp_id": rp,
        "expected_origin": cfg.public_url,
        "require_user_verification": True,
    }
    if add:
        verified = wa.verify_registration_response(**args)
        keys[bytes_to_base64url(verified.credential_id)] = {
            "public": bytes_to_base64url(verified.credential_public_key),
            "count": verified.sign_count,
        }
        put("owner", owner)
        audit("添加通行密钥")
        return {"ok": True}
    record = keys[cred["id"]]
    result = wa.verify_authentication_response(
        **args,
        credential_public_key=base64url_to_bytes(record["public"]),
        credential_current_sign_count=record["count"],
    )
    record["count"] = result.new_sign_count
    second(owner, d.get("otp"))
    put("owner", owner)
    return session(request, response, "Passkey")
