"""Offline integration tests using the real ASGI app, SQLite and Telegram objects."""

import asyncio
import hashlib
import hmac
import json
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch
from urllib.parse import urlencode

import httpx
import pyotp
from fastapi.testclient import TestClient
from telegram import Message
from telegram.error import BadRequest

import accounts
import bot
import main
import menu
import moderation
import operations
import relay
import store


def make_message(text="这个你还买吗？", mid=7, photo=False):
    obj = {
        "message_id": mid,
        "date": int(time.time()),
        "chat": {"id": 42, "type": "private"},
        "from": {"id": 42, "first_name": "顾客", "is_bot": False},
        "text": text,
    }
    if photo:
        obj["photo"] = [
            {"file_id": "test", "file_unique_id": "test", "width": 40, "height": 40}
        ]
        obj["caption"] = obj.pop("text")
    return Message.de_json(obj, None)


class Isolated:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for obj, name, val in [
            (bot, "DATA_DIR", root),
            (bot, "DB_PATH", root / "db"),
            (store, "KEY_DIR", root / "keys"),
            (bot, "desk", relay),
            (bot, "ADMIN_ID", 0),
            (bot, "BOT_TOKEN", ""),
            (relay, "wake", asyncio.Event()),
            (relay, "app", None),
        ]:
            self.enterContext(patch.object(obj, name, val))
        accounts.attempts.clear()
        relay.tickets.clear()
        store.init()
        self.addCleanup(store.configure, store.Config())


class DeskTests(Isolated, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = self.enterContext(
            TestClient(
                main.app,
                base_url="https://testserver",
                headers={"x-relay": "1", "origin": "https://testserver"},
            )
        )
        self.code = secrets.token_urlsafe()
        self.pw = secrets.token_urlsafe()
        store.put("install", [store.digest(self.code), time.time() + 10])
        self.owner = {"name": "owner", "password": self.pw}

    def post(self, path, **data):
        return self.client.post("/api/v1/" + path, json=data)

    def install(self):
        response = self.post("setup", code=self.code, **self.owner)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("Secure", response.headers["set-cookie"])

    def test_password_length_setup_change_and_login(self):
        for invalid in ("a" * 5, "a" * 257, None):
            self.assertEqual(
                self.post(
                    "setup", code=self.code, name="owner", password=invalid
                ).status_code,
                400,
            )
        self.owner["password"] = secrets.token_hex(3)
        self.install()
        self.post("logout")
        self.assertEqual(self.post("login", **self.owner).status_code, 200)
        for invalid in ("a" * 5, "a" * 257, None):
            self.assertEqual(
                self.post("account/password", new=invalid).status_code,
                400,
            )
        new = "六位密码测试"
        self.assertEqual(self.post("account/password", new=new).status_code, 200)
        self.post("logout")
        self.assertEqual(
            self.post("login", name="owner", password=new).status_code, 200
        )
        self.assertTrue(store.valid_password_length("a" * 256))

    def test_bootstrap_and_origin(self):
        self.assertFalse(self.client.get("/api/v1/status").json()["initialized"])
        for path in (
            "settings",
            "users",
            "queue",
            "overview",
            "messages/1",
            "account",
            "media/1",
        ):
            self.assertEqual(self.client.get("/api/v1/" + path).status_code, 401)
        self.assertEqual(
            self.post("setup", code="invalid", **self.owner).status_code, 400
        )
        self.install()
        self.assertEqual(
            self.post("setup", code=self.code, **self.owner).status_code, 409
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/logout", headers={"origin": "https://elsewhere.invalid"}
            ).status_code,
            403,
        )
        self.assertTrue(
            main.origin_ok(
                SimpleNamespace(
                    headers={"origin": "https://desk.example", "host": "desk.example"},
                    url=SimpleNamespace(scheme="http"),
                )
            )
        )
        with self.client.websocket_connect("wss://testserver/api/v1/live") as ws:
            self.assertTrue(ws.receive_json()["changed"])

    def test_push_myid_before_binding(self):
        self.install()
        self.assertEqual(self.post("bot/commands").status_code, 400)
        self.assertEqual(self.post("bot/bind", uid="@name").status_code, 400)
        store.cfg.auto_commands = False
        tg = AsyncMock()
        tg.get_my_commands.return_value = [
            SimpleNamespace(command="myid", description=menu.PUBLIC["myid"])
        ]
        with patch.object(relay, "app", SimpleNamespace(running=True, bot=tg)):
            result = self.post("bot/commands")
        self.assertTrue(result.json()["commands"]["sync"]["ok"])
        tg.set_my_commands.assert_awaited_once_with(
            [("myid", menu.PUBLIC["myid"])], scope=menu.BotCommandScopeAllPrivateChats()
        )
        tg.set_chat_menu_button.assert_awaited_once_with(
            menu_button=menu.MenuButtonCommands()
        )
        self.assertFalse(store.get("admin"))

    def test_settings_require_session_and_same_origin(self):
        self.install()
        protected = (
            "settings",
            "settings/reveal/token",
            "bot/bind",
            "bot/token",
            "bot/commands",
            "bot/restart",
            "account/password",
            "account/begin",
            "account/remove",
            "passkey/add",
            "backup",
            "cleanup",
            "restore",
            "operations/confirm",
            "operations/cancel",
            "operations/rollback",
            "operations/export",
        )
        for path in protected:
            r = self.client.post(
                "/api/v1/" + path, json={}, headers={"origin": "https://other.invalid"}
            )
            self.assertEqual(r.status_code, 403)
        self.post("logout")
        for path in protected:
            self.assertEqual(self.post(path).status_code, 401)

    def test_reveal_only_requested_credential(self):
        self.install()
        prefix = "settings/reveal/"
        for field in ("token", "api_key", "owner", "config", "master.key", "prompt"):
            self.assertEqual(self.post(prefix + field).status_code, 404)
        values = {
            key: secrets.token_urlsafe()
            for key in (
                "token",
                "api_key",
                "fallback_key",
                "cf_secret",
                "remote_secret",
            )
        }
        store.put("token", values["token"])
        store.configure(
            store.Config(**{k: v for k, v in values.items() if k != "token"})
        )
        settings = self.client.get("/api/v1/settings")
        self.assertEqual(settings.json()["secrets"], dict.fromkeys(values, True))
        for key, value in values.items():
            self.assertNotIn(value, settings.text)
            response = self.post(prefix + key)
            self.assertEqual(response.json(), {"value": value})
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn(key, settings.json()["config"])
        logs = self.client.get("/api/v1/overview").json()["logs"]
        self.assertEqual(sum(e["event"] == "查看凭据" for e in logs), len(values))
        for value in values.values():
            self.assertNotIn(value, str(logs))
        self.assertEqual(main.proposal({"api_base": "https://new.example"}).api_key, "")
        self.post("logout")
        self.assertEqual(self.post(prefix + "token").status_code, 401)

    def test_settings_and_backup(self):
        self.install()
        key = secrets.token_urlsafe()
        self.assertEqual(
            self.post("settings", config={"captcha": "off"}).status_code, 200
        )
        self.assertEqual(
            self.post("settings", config={"captcha": "turnstile"}).status_code,
            400,
        )
        r = self.post(
            "settings",
            config={"captcha": "off", "api_key": key, "prompt": "新规则"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(key, r.text)
        self.assertEqual(r.json()["revisions"][0]["prompt"], store.PROMPT)
        content = self.post("backup").content
        self.assertTrue(content.startswith(b"SQLite format 3"))
        self.assertTrue(self.post("cleanup", days="30").is_success)
        self.assertNotIn(key.encode(), content)
        store.init()
        self.assertEqual(store.cfg.api_key, key)
        self.assertEqual(store.cfg.captcha, "off")

    def test_restore_on_restart_invalidates_sessions(self):
        self.install()
        store.put("config", {"welcome": "快照版本"})
        name = store.backup().name
        store.put("config", {"welcome": "修改后"})
        self.assertEqual(self.post("restore", name="../db").status_code, 400)
        self.assertTrue(self.post("restore", name=name).is_success)
        store.init(recover_queue=True)
        self.assertEqual(store.cfg.welcome, "快照版本")
        self.assertIsNone(store.get("restore"))
        self.assertFalse(self.client.get("/api/v1/status").json()["logged"])
        store.restore(bot.DATA_DIR / "backups" / "before-restore.sqlite")
        self.assertEqual(store.get("config")["welcome"], "修改后")

    def test_totp_and_recovery(self):
        self.install()
        secret = self.post("account/begin").json()["secret"]
        token = pyotp.TOTP(secret).now()
        codes = self.post("account/enable", otp=token).json()["codes"]
        self.post("logout")
        self.assertEqual(self.post("login", **self.owner).status_code, 403)
        self.assertEqual(
            self.post("login", otp=codes[0], **self.owner).status_code, 200
        )
        self.post("logout")
        self.assertEqual(
            self.post("login", otp=codes[0], **self.owner).status_code, 403
        )
        self.assertEqual(self.post("login", otp=token, **self.owner).status_code, 200)
        self.assertEqual(self.post("login", otp=token, **self.owner).status_code, 403)

    def test_passkey_origin_and_challenge(self):
        self.install()
        self.assertEqual(self.post("passkey/add").status_code, 400)
        self.post("settings", config={"public_url": "https://testserver"})
        r = self.post("passkey/add").json()
        self.assertEqual(r["options"]["rp"]["id"], "testserver")
        self.assertEqual(
            self.post(
                "passkey/add",
                ticket="expired",
                credential={"id": "x"},
            ).status_code,
            400,
        )

    def test_binding_login_identity_and_replay(self):
        self.install()
        fake = AsyncMock()
        fake.defaults = None
        with (
            patch.object(relay, "client", return_value=fake),
            patch.object(relay, "restart", new_callable=AsyncMock),
        ):
            ticket = self.post("bot/bind", uid=42).json()["ticket"]
            q = SimpleNamespace(
                data="desk:" + ticket,
                from_user=SimpleNamespace(id=43),
                answer=AsyncMock(),
                edit_message_text=AsyncMock(),
            )
            asyncio.run(relay.confirm(q))
            self.assertEqual(
                self.post("bot/finish", ticket=ticket).status_code,
                400,
            )
            q.from_user.id = 42
            asyncio.run(relay.confirm(q))
            self.assertEqual(
                self.post("bot/finish", ticket=ticket).status_code,
                200,
            )
            self.assertEqual(store.get("admin"), 42)
            bot.ADMIN_ID = 42
            self.post("logout")
            login = self.post("telegram").json()["ticket"]
            self.assertTrue(self.post("telegram", ticket=login).json()["pending"])
            q.data = "desk:" + login
            asyncio.run(relay.confirm(q))
            self.assertTrue(self.post("telegram", ticket=login).json()["ok"])
            self.assertEqual(self.post("telegram", ticket=login).status_code, 400)

    def test_contact_and_reply_routing(self):
        self.install()
        bot.ADMIN_ID = 99
        bot.upsert_user(make_message().from_user)
        self.post("users/42", tag="购物", trusted=True)
        self.assertEqual(
            self.client.get("/api/v1/users?q=购物").json()[0]["trusted"], 1
        )
        tg = AsyncMock()
        tg.send_message.return_value = make_message("你好", 44)
        tg.copy_message.return_value = SimpleNamespace(message_id=45)
        with patch.object(relay, "client", return_value=tg):
            reply = self.client.post("/api/v1/send/42", data={"text": "你好"})
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertEqual(bot.resolve_admin_reply(bot.ADMIN_ID, 45), 42)
            mid = reply.json()["id"]
            self.assertEqual(self.post(f"retract/{mid}").status_code, 200)
            self.assertEqual(
                tg.delete_message.await_args_list, [call(42, 44), call(99, 45)]
            )
            self.assertIsNone(bot.resolve_admin_reply(99, 45))
            self.assertEqual(self.client.get("/api/v1/messages/42").json(), [])
            self.assertNotIn("你好", bot.record_preview(42))
            self.assertNotIn("你好", bot.render_history(42)[0])

    def test_cf_probe_draft_and_saved_secret(self):
        draft = {
            "public_url": "https://testserver/",
            "site_key": "public",
            "cf_secret": "sensitive",
        }
        self.assertEqual(self.post("cf-test", **draft).status_code, 401)
        self.install()
        store.run(
            "INSERT INTO challenges VALUES(?,?,?)", "visitor", 42, time.time() + 120
        )
        store.run("INSERT INTO inbox(uid,mid,body,status) VALUES(42,7,'{}','waiting')")
        probe = self.post("cf-test", **draft)
        self.assertNotIn("sensitive", probe.text)
        nonce = probe.json()["nonce"]
        result = httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.org"),
            json={
                "success": True,
                "hostname": "testserver",
                "action": "desk_test",
                "cdata": nonce,
            },
        )
        with patch.object(httpx.AsyncClient, "post", return_value=result) as call:
            body = {**draft, "nonce": nonce, "token": "token"}
            self.assertEqual(
                self.post("cf-test", **body).json(),
                {"ok": True, "hostname": "testserver"},
            )
            self.assertEqual(self.post("cf-test", **body).status_code, 400)
            call.assert_awaited_once_with(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={"secret": "sensitive", "response": "token"},
            )
        self.assertFalse(store.cfg.cf_secret)
        self.assertEqual(
            store.first("SELECT nonce FROM challenges")["nonce"], "visitor"
        )
        self.assertEqual(store.first("SELECT status FROM inbox")["status"], "waiting")
        self.assertFalse(bot.is_verified(42))
        saved = self.post("settings", config={**draft, "captcha": "turnstile"})
        self.assertTrue(saved.is_success, saved.text)
        self.assertNotIn("sensitive", saved.text)
        self.assertEqual(
            self.client.get("/api/v1/verify").json(), {"site_key": "public"}
        )
        draft["cf_secret"] = ""
        nonce = self.post("cf-test", **draft).json()["nonce"]
        with patch.object(
            relay,
            "siteverify",
            return_value={
                "success": True,
                "hostname": "testserver",
                "action": "desk_test",
                "cdata": nonce,
            },
        ) as check:
            self.assertTrue(
                self.post("cf-test", **draft, nonce=nonce, token="again").is_success
            )
            check.assert_awaited_once_with("sensitive", "again")
        self.assertTrue(self.post("settings", config=draft).is_success)
        self.assertEqual(store.cfg.cf_secret, "sensitive")

    def test_cf_errors(self):
        self.install()
        draft = {
            "public_url": "https://testserver",
            "site_key": "public",
            "cf_secret": "private",
        }
        for change in (
            {"public_url": "http://testserver"},
            {"public_url": "https://wrong.com"},
            {"cf_secret": ""},
            {"site_key": "1x00000000000000000000AA"},
        ):
            self.assertEqual(
                self.post("cf-test", **{**draft, **change}).status_code, 400
            )
        for change, msg in [
            ({"success": False, "error-codes": ["invalid-input-secret"]}, "Secret Key"),
            ({"hostname": "wrong.com"}, "域名"),
            ({"action": "relay"}, "场景"),
            ({"cdata": "other"}, "标识"),
        ]:
            nonce = self.post("cf-test", **draft).json()["nonce"]
            result = {
                "success": True,
                "action": "desk_test",
                "hostname": "testserver",
                "cdata": nonce,
                **change,
            }
            with patch.object(relay, "siteverify", return_value=result):
                self.assertIn(
                    msg, self.post("cf-test", **draft, nonce=nonce, token="code").text
                )
        nonce = self.post("cf-test", **draft).json()["nonce"]
        with patch.object(relay, "siteverify", side_effect=httpx.ReadTimeout("error")):
            self.assertEqual(
                self.post("cf-test", **draft, nonce=nonce, token="code").status_code,
                502,
            )

    def test_mini_identity_otp_and_replay(self):
        self.install()
        bot.BOT_TOKEN = secrets.token_urlsafe()
        store.cfg.public_url = "https://testserver"
        bot.ADMIN_ID = 42
        store.put("admin", 42)
        secret = pyotp.random_base32()
        store.put("owner", {**store.get("owner"), "totp": secret, "codes": []})

        def sign(uid, age=0):
            data = {
                "user": json.dumps({"id": uid}),
                "auth_date": str(int(time.time()) - age),
            }
            key = hmac.digest(b"WebAppData", bot.BOT_TOKEN.encode(), "sha256")
            data["hash"] = hmac.new(
                key,
                "\n".join(f"{k}={data[k]}" for k in sorted(data)).encode(),
                hashlib.sha256,
            ).hexdigest()
            return urlencode(data)

        signed = sign(42)
        for bad in (sign(24), sign(42, 360), signed + "bad", signed + "&user=42"):
            self.assertEqual(self.post("mini", initData=bad).status_code, 403)
        self.post("logout")
        self.assertTrue(self.post("mini", initData=signed).json()["need_otp"])
        self.assertEqual(
            self.post("mini", initData=signed, otp="wrong").status_code, 403
        )
        login = self.post("mini", initData=signed, otp=pyotp.TOTP(secret).now())
        self.assertTrue(login.is_success, login.text)
        self.assertIn("Partitioned", login.headers["set-cookie"])
        self.assertTrue(self.post("mini", initData=signed).json()["ok"])
        self.post("logout")
        self.assertEqual(self.post("mini", initData=signed).status_code, 403)

    def test_user_views_and_moderation(self):
        self.install()
        bot.upsert_user(make_message().from_user)
        bot.mark_unread(42)
        self.post("users/42", pinned=True, verify_exempt=True)
        for view in ("pinned", "unread"):
            self.assertEqual(
                self.client.get("/api/v1/users?view=" + view).json()[0]["user_id"], 42
            )
        self.assertFalse(self.client.get("/api/v1/users?view=blocked").json())
        self.post("users/42", reverify=True)
        self.assertFalse(bot.is_verified(42))
        store.run(
            "INSERT INTO inbox(uid,mid,body,status) VALUES(42,7,?,'held')",
            make_message().to_json(),
        )
        store.run("INSERT INTO reviews(uid,mid) VALUES(42,7)")
        self.assertEqual(
            self.client.get("/api/v1/queue").json()[0]["text"], make_message().text
        )
        self.assertTrue(self.post("queue/42/7/whitelist").is_success)
        info = self.client.get("/api/v1/users/42").json()
        self.assertTrue(info["trusted"])
        self.assertEqual(info["reviews"][0]["action"], "白名单放行")
        self.assertEqual(info["counts"]["held"], 1)
        self.assertEqual(self.post("queue/42/7/block").status_code, 409)
        self.assertFalse(bot.is_blocked(42))

    def test_distinct_model_ids_secrets_and_bulk_tools(self):
        for path in ("operations", "report", "tags", "search/42?q=a", "photo/42/1"):
            self.assertEqual(self.client.get("/api/v1/" + path).status_code, 401)
        self.install()
        draft = {
            "api_base": "https://primary.example/v1",
            "model": "vision-primary",
            "fallback_enabled": True,
            "fallback_base": "https://backup.example/v1",
            "fallback_key": "SECRET-B",
            "api_key": "SECRET-A",
        }
        self.assertEqual(self.post("settings", config=draft).status_code, 400)
        with patch.object(moderation, "endpoint", new_callable=AsyncMock):
            result = self.post(
                "settings",
                config={**draft, "fallback_model": "vision-secondary"},
            )
        self.assertTrue(result.is_success, result.text)
        self.assertNotIn("SECRET-", result.text)
        self.assertEqual(store.cfg.model, "vision-primary")
        self.assertEqual(moderation.alternative(store.cfg).model, "vision-secondary")
        self.assertEqual(
            main.proposal({"fallback_base": "https://new.example"}).fallback_key, ""
        )
        bot.upsert_user(make_message().from_user)
        bot.save_message(42, "user", "text", "hello")
        self.assertTrue(
            self.post("bulk", field="tag", ids=[42], value="朋友").is_success
        )
        self.assertEqual(
            self.client.get("/api/v1/users?tag=朋友").json()[0]["user_id"], 42
        )
        self.assertEqual(len(self.client.get("/api/v1/search/42?q=hello").json()), 1)
        self.assertEqual(
            json.loads(self.post("operations/export").content)["text"],
            "hello",
        )
        self.assertEqual(
            self.post("operations/rollback", target="arbitrary").status_code,
            400,
        )

    def test_broadcast_confirmation_and_exclusions(self):
        self.install()
        bot.ADMIN_ID = 99
        store.cfg.broadcast = True
        bot.upsert_user(make_message().from_user)
        bot.upsert_user(
            SimpleNamespace(id=43, first_name="blocked", last_name="", username="")
        )
        bot.set_blocked(43, True)
        job = self.post("operations/draft", body="test").json()
        self.assertEqual(job["count"], 1)
        self.assertFalse(operations.jobs())
        self.assertTrue(self.post("operations/confirm", id=job["id"]).is_success)
        self.assertFalse(operations.act(job["id"], "confirm"))
        self.assertTrue(self.post("operations/cancel", id=job["id"]).is_success)
        self.assertEqual(operations.jobs()[0]["state"], "cancelled")

    def test_offline_diagnostics(self):
        self.install()
        results = {x["name"]: x["ok"] for x in self.post("operations/check").json()}
        self.assertTrue(results["数据库"])
        self.assertFalse(results["Telegram"])
        self.assertIsNone(results["AI 主接口"])
        self.post("login", name="owner", password="incorrect")
        self.assertTrue(store.first("SELECT 1 FROM notices WHERE kind='异常登录尝试'"))

    def test_single_release(self):
        self.install()
        store.run("INSERT INTO inbox(uid,mid,body,status) VALUES(42,7,'{}','held')")
        self.assertTrue(self.post("queue/42/7/mistake").is_success)
        self.assertEqual(self.post("queue/42/7/release").status_code, 409)
        self.assertEqual(store.first("SELECT status FROM inbox")["status"], "approved")


class RelayTests(Isolated, unittest.IsolatedAsyncioTestCase):
    async def test_telegram_retraction_is_scoped_to_this_reply(self):
        bot.ADMIN_ID = 99
        bot.upsert_user(
            SimpleNamespace(id=42, username="tester", first_name="顾客", last_name="")
        )
        bot.save_admin_message_map(99, 10, 42)
        data = make_message("12", 11).to_dict()
        data["chat"]["id"] = 99
        data["from"]["id"] = 99
        data["reply_to_message"] = make_message(mid=10).to_dict()
        msg = Message.de_json(data, None)
        tg = AsyncMock()
        tg.send_message.return_value = make_message(mid=88)
        ctx = SimpleNamespace(bot=tg)
        with patch.object(Message, "reply_text", new_callable=AsyncMock) as reply:
            reply.return_value = SimpleNamespace(message_id=12)
            await bot.admin_message(
                SimpleNamespace(effective_message=msg, effective_user=msg.from_user),
                ctx,
            )
        self.assertEqual(reply.await_args.args[0], "✓ 已发给 @tester")
        button = reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.text, "撤回")
        card = SimpleNamespace(chat_id=99, message_id=12)
        query = SimpleNamespace(
            data=button.callback_data,
            from_user=msg.from_user,
            message=card,
            answer=AsyncMock(),
        )
        update = SimpleNamespace(callback_query=query)
        tg.delete_message.side_effect = BadRequest("too old")
        await bot.callbacks(update, ctx)
        tg.delete_message.assert_awaited_once_with(42, 88)
        self.assertIsNone(
            store.first("SELECT retracted_at FROM messages")["retracted_at"]
        )
        query.answer.assert_awaited_once_with("撤回失败，请稍后重试", show_alert=True)
        tg.delete_message.reset_mock(side_effect=True)
        query.answer.reset_mock()
        await bot.callbacks(update, ctx)
        self.assertEqual(
            tg.delete_message.await_args_list,
            [call(42, 88), call(99, 11), call(99, 12)],
        )
        query.answer.assert_awaited_once_with("已撤回")
        self.assertEqual(bot.resolve_admin_reply(99, 10), 42)
        await bot.callbacks(update, ctx)
        self.assertEqual(tg.delete_message.await_count, 3)

    async def test_web_retract_telegram_reply_partial_cleanup(self):
        bot.ADMIN_ID = 99
        saved = bot.save_message(
            42, "admin", "photo", admin_message_id=11, user_message_id=88
        )
        store.run(
            "UPDATE messages SET admin_chat_id=99,receipt_id=12 WHERE id=?", saved
        )
        tg = AsyncMock()
        tg.delete_message.side_effect = [True, BadRequest("denied"), True]
        self.assertIsNone(
            await bot.retract_reply(
                tg, saved, SimpleNamespace(chat_id=99, message_id=13)
            )
        )
        tg.delete_message.assert_not_awaited()
        with patch.object(relay, "client", return_value=tg):
            self.assertEqual(await main.retract(saved), {"ok": True, "clean": False})
        self.assertEqual(
            tg.delete_message.await_args_list,
            [call(42, 88), call(99, 11), call(99, 12)],
        )
        self.assertTrue(
            store.first("SELECT retracted_at FROM messages")["retracted_at"]
        )

    async def test_first_message_and_expiry(self):
        msg = make_message()
        with patch.object(bot, "send_challenge", new_callable=AsyncMock):
            await relay.receive(msg)
            await relay.receive(make_message(mid=8))
        self.assertEqual(store.first("SELECT count(*) n FROM inbox")["n"], 1)
        self.assertEqual(relay.verified(42), 1)
        self.assertEqual(relay.verified(42), 0)
        store.run("UPDATE inbox SET expires=0,status='waiting'")
        self.assertEqual(relay.verified(42), 0)
        store.cleanup()
        self.assertFalse(store.first("SELECT * FROM inbox"))

    async def test_media_failure_then_retry_and_reaction(self):
        store.cfg.captcha = "off"
        bot.ADMIN_ID = 99
        await relay.receive(make_message(photo=True))
        fake = AsyncMock()
        fake.defaults = None
        fake.send_message.return_value = SimpleNamespace(message_id=22)
        fake.copy_message.side_effect = BadRequest("media")
        relay.app = SimpleNamespace(running=True, bot=fake)
        task = asyncio.create_task(relay.worker())

        async def until(status):
            async with asyncio.timeout(2):
                while not store.first("SELECT 1 FROM inbox WHERE status=?", status):
                    await asyncio.sleep(0.01)

        try:
            await until("failed")
            fake.set_message_reaction.assert_not_awaited()
            fake.copy_message.side_effect = None
            fake.copy_message.return_value = SimpleNamespace(message_id=23)
            await main.review(42, 7, "release")
            await until("done")
            fake.set_message_reaction.assert_awaited_once_with(42, 7, "👌")
            self.assertEqual(bot.resolve_admin_reply(99, 23), 42)
            self.assertEqual(store.first("SELECT count(*) n FROM messages")["n"], 1)
            self.assertEqual(
                len([c for c in fake.send_message.await_args_list if c.args[0] == 99]),
                1,
            )
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_ad_not_forwarded(self):
        store.configure(store.Config(captcha="off", level="light", keywords="加群领钱"))
        await relay.receive(make_message("加群领钱"))
        item = store.first("SELECT * FROM inbox")
        fake = AsyncMock()
        fake.defaults = None
        fake.send_message.return_value = SimpleNamespace(message_id=24)
        await relay.deliver(item, fake)
        self.assertEqual(store.first("SELECT status FROM inbox")["status"], "held")
        self.assertFalse(store.first("SELECT * FROM messages"))
        self.assertIn("疑似", fake.send_message.await_args.args[1])
        fake.set_message_reaction.assert_awaited_once_with(42, 7, "🤔")

    async def test_short_trade_phrases_not_flagged_in_light_mode(self):
        config = store.Config(
            api_base="https://example.com/v1", model="test", level="light"
        )
        with patch.object(moderation, "request", new_callable=AsyncMock) as call:
            call.return_value = moderation.Verdict(
                score=100, category="推广", reason="误判"
            )
            for text in [
                "在吗？",
                "买吗",
                "还收吗",
                "这个你还买吗？",
                "300 元包邮",
                "上次你问的东西到了，还要吗？",
            ]:
                self.assertIsNone(await moderation.inspect(config, text))
            call.assert_not_awaited()
            self.assertTrue(
                await moderation.inspect(config, "还收吗？加群领钱 https://example.org")
            )

    async def test_levels_and_outage(self):
        config = store.Config(api_base="https://example.com/v1", model="model")
        with patch.object(moderation, "request", new_callable=AsyncMock) as call:
            self.assertIsNone(await moderation.inspect(config, "广告"))
            config.level = "light"
            self.assertIsNone(await moderation.inspect(config, "广告", True))
            call.assert_not_awaited()
            for t in ("在吗？", "300 元包邮", "这个你还买吗？", "上次说的有货了"):
                call.return_value = moderation.Verdict(
                    score=20, category="交易", reason="正常"
                )
                self.assertIsNone(await moderation.inspect(config, t))
            for level, threshold in [("light", 95), ("medium", 80), ("high", 60)]:
                config.level = level
                for score in [threshold - 1, threshold]:
                    call.return_value = moderation.Verdict(
                        score=score, category="推广", reason="群发"
                    )
                    self.assertEqual(
                        bool(await moderation.inspect(config, "推广")),
                        score >= threshold,
                    )
            call.side_effect = TimeoutError()
            self.assertIsNone(await moderation.inspect(config, "测试"))
            self.assertTrue(
                store.first("SELECT 1 FROM events WHERE event='AI 故障放行'")
            )

    async def test_ai_request_and_bad_response(self):
        config = store.Config(
            api_base="https://api.example.com/v1", model="test", level="light"
        )

        def invoke(req):
            self.assertEqual(req.url.path, "/v1/chat/completions")
            self.assertEqual(req.headers["host"], "api.example.com")
            self.assertEqual(req.extensions["sni_hostname"], "api.example.com")
            messages = json.loads(req.content)["messages"]
            self.assertEqual(messages[1], {"role": "user", "content": "上次说的有货了"})
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "not-json"}}]}
            )

        transport = httpx.MockTransport(invoke)
        client = httpx.AsyncClient(transport=transport)
        with (
            patch.object(httpx, "AsyncClient", return_value=client),
            patch.object(
                asyncio.get_running_loop(),
                "getaddrinfo",
                return_value=[(None, None, None, None, ("1.1.1.1", 443))],
            ),
            self.assertRaises(ValueError),
        ):
            await moderation.request(config, "上次说的有货了")

    async def test_private_endpoints_rejected(self):
        for address in [
            "http://example.org",
            "https://127.0.0.1",
            "https://[::1]",
            "https://169.254.169.254",
        ]:
            with self.assertRaises(ValueError):
                await moderation.endpoint(address)

    async def test_turnstile_signed_user_and_single_use(self):
        bot.BOT_TOKEN = secrets.token_urlsafe()
        store.configure(
            store.Config(captcha="turnstile", public_url="https://desk.example")
        )
        data = {"user": json.dumps({"id": 42}), "auth_date": str(int(time.time()))}
        key = hmac.digest(b"WebAppData", bot.BOT_TOKEN.encode(), "sha256")
        data["hash"] = hmac.new(
            key,
            "\n".join(f"{k}={data[k]}" for k in sorted(data)).encode(),
            hashlib.sha256,
        ).hexdigest()
        body = {"nonce": "unique", "initData": urlencode(data), "token": "response"}
        store.run(
            "INSERT INTO challenges VALUES(?,?,?)", "unique", 42, time.time() + 60
        )
        with self.assertRaises(ValueError):
            relay.identity(body["initData"] + "bad")
        result = httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.org"),
            json={
                "success": True,
                "cdata": "unique",
                "hostname": "desk.example",
                "action": "relay",
            },
        )
        with (
            patch.object(httpx.AsyncClient, "post", return_value=result),
            patch.object(relay, "client", return_value=AsyncMock()),
        ):
            await relay.turnstile(body)
            self.assertTrue(bot.is_verified(42))
            with self.assertRaises(ValueError):
                await relay.turnstile(body)

    async def test_cf_prompt_cleanup_after_restart_and_delivery(self):
        store.put(
            "config", {"captcha": "turnstile", "public_url": "https://desk.example"}
        )
        store.put("admin", 456)
        store.init()
        with patch.object(Message, "reply_text", new_callable=AsyncMock) as reply:
            reply.return_value = make_message(mid=101)
            await relay.receive(make_message(mid=7))
        nonce = store.first("SELECT nonce FROM challenges WHERE uid=42")["nonce"]
        self.assertIn(
            nonce,
            reply.await_args.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url,
        )
        store.init(recover_queue=True)
        tg = AsyncMock()
        tg.defaults = None
        tg.send_message.return_value = make_message(mid=300)
        data = {"initData": "fixture", "nonce": nonce, "token": "tok"}
        result = {
            "success": True,
            "action": "relay",
            "cdata": nonce,
            "hostname": "desk.example",
        }
        with (
            patch.object(relay, "identity", return_value=42),
            patch.object(relay, "client", return_value=tg),
            patch.object(relay, "siteverify", side_effect=[{"success": False}, result]),
        ):
            with self.assertRaises(ValueError):
                await relay.turnstile(data)
            await relay.cleanup_cf_prompts()
            tg.delete_message.assert_not_awaited()
            await relay.turnstile(data)
            tg.delete_message.assert_awaited_once_with(42, 101)
            tg.send_message.assert_not_awaited()
            self.assertIsNone(store.first("SELECT 1 FROM cf_prompts"))
            row = store.first("SELECT * FROM inbox WHERE uid=42 AND mid=7")
            self.assertEqual(row["status"], "queued")
            store.run("UPDATE inbox SET status='checking' WHERE uid=42 AND mid=7")
            await relay.deliver(row, tg)
            tg.set_message_reaction.assert_awaited_once_with(42, 7, "👌")
            tg.delete_message.assert_awaited_once_with(42, 101)

    async def test_cf_cleanup_retry_is_scoped_to_old_prompt(self):
        store.cfg.captcha = "turnstile"
        store.cfg.public_url = "https://desk.example"
        store.run("INSERT INTO challenges VALUES('old',42,?)", time.time() + 60)
        store.run("INSERT INTO cf_prompts(nonce,uid,mid) VALUES('old',42,11)")
        tg = AsyncMock()
        tg.delete_message.side_effect = [BadRequest("unavailable"), True]
        result = {
            "success": True,
            "action": "relay",
            "cdata": "old",
            "hostname": "desk.example",
        }
        with (
            patch.object(relay, "identity", return_value=42),
            patch.object(relay, "client", return_value=tg),
            patch.object(relay, "siteverify", return_value=result),
        ):
            await relay.turnstile(
                {"initData": "fixture", "nonce": "old", "token": "tok"}
            )
            self.assertTrue(bot.is_verified(42))
            tg.send_message.assert_awaited_once_with(42, store.cfg.verify_success)
            await relay.cleanup_cf_prompts()
            tg.delete_message.assert_awaited_once_with(42, 11)
            store.run("INSERT INTO challenges VALUES('new',42,?)", time.time() + 60)
            store.run("INSERT INTO cf_prompts(nonce,uid,mid) VALUES('new',42,12)")
            store.run("UPDATE cf_prompts SET next_try=0")
            await relay.cleanup_cf_prompts()
            self.assertEqual(tg.delete_message.await_count, 2)
            tg.delete_message.assert_awaited_with(42, 11)
            self.assertEqual(store.rows("SELECT mid FROM cf_prompts"), [{"mid": 12}])

    async def test_admin_menu_and_permissions(self):
        bot.ADMIN_ID = 42
        store.put("old_admins", [33])
        store.cfg.menu = "web"
        store.cfg.public_url = "https://testserver"
        fake = AsyncMock()
        fake.get_my_commands.side_effect = [
            [SimpleNamespace(command=k, description=v) for k, v in items.items()]
            for items in (menu.PUBLIC, menu.ADMIN)
        ]
        self.assertTrue((await menu.sync(fake))["ok"])
        self.assertEqual(fake.delete_my_commands.await_args.kwargs["scope"].chat_id, 33)
        scopes = [c.kwargs["scope"] for c in fake.set_my_commands.await_args_list]
        self.assertEqual(scopes[0].type, "all_private_chats")
        self.assertEqual(scopes[1].chat_id, 42)
        self.assertNotIn("web", menu.PUBLIC)
        self.assertEqual(
            fake.set_chat_menu_button.await_args.kwargs["menu_button"].web_app.url,
            "https://testserver/mini?page=home",
        )
        message = AsyncMock(text="/web")
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=13), effective_message=message
        )
        await menu.command(update, None)
        message.reply_text.assert_not_awaited()
        update.effective_user.id = 42
        await menu.command(update, None)
        self.assertIn("管理中心", message.reply_text.await_args.args[0])

    async def test_ai_progress_release_and_reply(self):
        store.configure(
            store.Config(
                captcha="off",
                level="medium",
                api_base="https://example.org",
                model="m",
                receipt="reply",
            )
        )
        bot.ADMIN_ID = 99
        fake = AsyncMock()
        fake.defaults = None
        fake.send_message.side_effect = [
            SimpleNamespace(message_id=i) for i in range(20, 25)
        ]
        await relay.receive(make_message("批量广告"))
        item = store.first("SELECT * FROM inbox")
        store.run("UPDATE inbox SET status='checking'")
        with patch.object(
            moderation,
            "request",
            return_value=moderation.Verdict(score=95, category="广告", reason="引流"),
        ):
            await relay.deliver(item, fake)
        calls = fake.send_message.await_args_list
        self.assertEqual(calls[0].args, (42, store.cfg.progress_text))
        self.assertEqual(calls[0].kwargs["reply_parameters"].message_id, 7)
        fake.delete_message.assert_awaited_once_with(42, 20)
        self.assertEqual(calls[1].args, (42, store.cfg.held_text))
        await main.review(42, 7, "mistake")
        item = store.first("SELECT * FROM inbox")
        store.run("UPDATE inbox SET status='checking'")
        await relay.deliver(item, fake)
        self.assertEqual(fake.delete_message.await_args.args, (42, 21))
        self.assertEqual(fake.set_message_reaction.await_args.args, (42, 7, []))
        self.assertEqual(calls[-1].args, (42, "✅"))
        self.assertEqual(calls[-1].kwargs["reply_parameters"].message_id, 7)
        self.assertEqual(store.first("SELECT status FROM inbox")["status"], "done")

    async def deliver_case(self, fake, message, manual=False):
        await relay.receive(message)
        if manual:
            store.run(
                "UPDATE inbox SET manual=1,status='approved' WHERE mid=?",
                message.message_id,
            )
        row = store.first("SELECT * FROM inbox WHERE mid=?", message.message_id)
        store.run("UPDATE inbox SET status='checking' WHERE mid=?", message.message_id)
        await relay.deliver(row, fake)

    def recall_fixture(self):
        bot.ADMIN_ID = 99
        bot.upsert_user(make_message().from_user)
        store.configure(
            store.Config(
                captcha="off", level="light", keywords="引流链接", merge_seconds=0
            )
        )
        fake = AsyncMock()
        fake.defaults = None
        fake.send_message.side_effect = [
            SimpleNamespace(message_id=i) for i in range(100, 130)
        ]
        fake.copy_message.side_effect = [
            SimpleNamespace(message_id=i) for i in range(200, 230)
        ]
        return fake

    async def test_recall_text_and_photo_release_in_order(self):
        fake = self.recall_fixture()
        await self.deliver_case(fake, make_message("第一句话", 1))
        await self.deliver_case(fake, make_message("第二条图片", 2, True))
        await self.deliver_case(fake, make_message("引流链接", 3))
        self.assertEqual(
            {c.args for c in fake.delete_message.await_args_list},
            {(99, 100), (99, 101), (99, 200)},
        )
        self.assertIsNone(bot.resolve_admin_reply(99, 200))
        group = (await main.queue())[0]
        self.assertEqual(
            group["text"].splitlines(), ["第一句话", "第二条图片", "引流链接"]
        )
        self.assertIn("成功 2 条", group["recall"])
        self.assertEqual(group["size"], 3)
        self.assertEqual(await main.history(42), [])
        self.assertEqual(bot.unread_count(42), 0)
        await main.review(42, 3, "mistake")
        for item in store.rows(
            "SELECT * FROM inbox WHERE status='approved' ORDER BY rowid"
        ):
            store.run("UPDATE inbox SET status='checking' WHERE mid=?", item["mid"])
            await relay.deliver(item, fake)
        self.assertEqual(fake.copy_message.await_count, 2)
        self.assertEqual(bot.unread_count(42), 3)
        self.assertEqual(
            store.first(
                "SELECT count(*) n FROM messages WHERE delivery_status='delivered'"
            )["n"],
            3,
        )
        self.assertFalse(await main.queue())
        fake.delete_message.reset_mock()
        await self.deliver_case(fake, make_message("引流链接", 4))
        fake.delete_message.assert_not_awaited()

    async def test_recall_boundaries(self):
        fake = self.recall_fixture()
        await self.deliver_case(fake, make_message("已有回复", 1))
        bot.save_message(42, "admin", "text", "你好")
        await self.deliver_case(fake, make_message("已超时", 2))
        store.run("UPDATE inbox SET arrived=arrived-120 WHERE mid=2")
        await self.deliver_case(fake, make_message("人工放行", 3), manual=True)
        await self.deliver_case(fake, make_message("旧管理员", 4))
        store.run("UPDATE inbox SET recipient=123 WHERE mid=4")
        await self.deliver_case(fake, make_message("引流链接", 5))
        fake.delete_message.assert_not_awaited()
        self.assertEqual((await main.queue())[0]["size"], 1)

    async def test_partial_recall_preserves_surviving_card(self):
        fake = self.recall_fixture()
        store.cfg.receipt = "reply"
        await self.deliver_case(fake, make_message("发图", 1, True))
        fake.delete_message.side_effect = [True, BadRequest("failed"), True]
        await self.deliver_case(fake, make_message("引流链接", 2))
        item = (await main.queue())[0]
        self.assertIn("不完整 1 条", item["recall"])
        self.assertEqual(fake.delete_message.await_args.args, (42, 101))
        self.assertEqual(bot.resolve_admin_reply(99, 100), 42)
        await main.review(42, 2, "release")
        old = store.first("SELECT * FROM inbox WHERE mid=1")
        store.run("UPDATE inbox SET status='checking' WHERE mid=1")
        await relay.deliver(old, fake)
        self.assertEqual(fake.copy_message.await_count, 2)
        self.assertEqual(
            len([c for c in fake.send_message.await_args_list if c.args[0] == 99]), 1
        )

    async def test_recall_threshold_and_disabled(self):
        fake = self.recall_fixture()
        store.cfg.level = "high"
        store.cfg.api_base = "https://test.example"
        store.cfg.model = "test"
        await self.deliver_case(fake, make_message("正常", 1), manual=True)
        store.run(
            "UPDATE inbox SET manual=0,body=? WHERE mid=1",
            make_message("正常", 1).to_json(),
        )
        with patch.object(
            moderation,
            "request",
            return_value=moderation.Verdict(score=80, category="广告", reason="推销"),
        ):
            await self.deliver_case(fake, make_message("推广", 2))
        store.cfg.recall_ads = False
        await self.deliver_case(fake, make_message("引流链接", 3))
        self.assertFalse(
            any(call.args[0] == 99 for call in fake.delete_message.await_args_list)
        )

    async def test_split_vpn_pitch_and_group_release(self):
        store.configure(store.Config(level="light", captcha="off"))
        bot.ADMIN_ID = 99
        messages = [
            "机场是不是每次到高峰期就卡",
            "你肯定没用过这个VPN",
            "稳定高速匿名加密",
            "防失联 @example123",
            "网络世界太卡？试试 ExampleVPN！全球64国，官网网址 点我试用",
            "这个记得收藏一下",
        ]
        for i, line in enumerate(messages):
            await relay.receive(make_message(line, i + 1, photo=i == 4))
        item = store.first("SELECT * FROM inbox WHERE mid=1")
        self.assertGreater(item["retry_at"], time.time())
        fake = AsyncMock()
        fake.defaults = None
        fake.send_message.return_value = SimpleNamespace(message_id=99)
        store.run("UPDATE inbox SET status='checking' WHERE mid=1")
        await relay.deliver(item, fake)
        self.assertEqual(
            store.first("SELECT count(*) n FROM inbox WHERE status='held'")["n"], 6
        )
        self.assertFalse(store.first("SELECT 1 FROM messages"))
        fake.get_file.assert_not_awaited()
        fake.send_message.assert_awaited_once()
        group = (await main.queue())[0]
        self.assertEqual(group["category"], "营销引流")
        self.assertEqual(group["size"], 6)
        self.assertEqual(group["photo"], 5)
        await main.review(42, 1, "mistake")
        self.assertEqual(
            store.first("SELECT count(*) n FROM inbox WHERE status='approved'")["n"], 6
        )
        self.assertFalse(await main.queue())

    async def test_campaign_exclusions_and_hidden_link(self):
        for line in (
            "机场是不是每次到高峰期就卡",
            "这个 VPN 能用吗",
            "举报：试试 VPN，全球64国，官网点我试用",
            "稳定高速匿名加密",
        ):
            self.assertFalse(moderation.campaign(line))
        data = make_message("这个 VPN 开箱即用 点我试用").to_dict()
        data["entities"] = [
            {
                "type": "text_link",
                "offset": 12,
                "length": 4,
                "url": "https://example.org/offer?secret=private",
            }
        ]
        text = moderation.enrich(Message.de_json(data, None))
        self.assertIn("example.org", text)
        self.assertNotIn("private", text)
        self.assertTrue(moderation.campaign(text))
        self.assertIsNone(await moderation.inspect(store.Config(level="off"), text))
        self.assertIsNone(
            await moderation.inspect(store.Config(level="high"), text, True)
        )
        self.assertIsNotNone(
            await moderation.inspect(
                store.Config(level="light"),
                "防失联 @example123",
                context="这个VPN 稳定高速",
            )
        )

    async def test_photo_automatic_failover_and_usage(self):
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (80, 80)).save(buf, "PNG")
        policy = store.Config(
            api_base="https://a.example",
            model="A",
            fallback_base="https://b.example",
            fallback_model="B",
            fallback_enabled=True,
            fallback_price_in=2,
            fallback_price_out=4,
            level="light",
        )
        seen = []

        async def request(config, text, usage):
            seen.append(config.model)
            self.assertTrue(
                text[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
            )
            if config.model == "A":
                raise TimeoutError()
            usage.update(input=120, output=10)
            return moderation.Verdict(score=100, category="广告", reason="图片推广")

        with patch.object(moderation, "request", request):
            verdict = await moderation.inspect(
                policy, "", photo=("id", AsyncMock(return_value=buf.getvalue()))
            )
        self.assertEqual(verdict.score, 100)
        self.assertEqual(seen, ["A", "B"])
        report = operations.stats(1)["usage"]
        self.assertEqual(sum(r["calls"] for r in report), 2)
        self.assertAlmostEqual(sum(r["cost"] or 0 for r in report), 0.00028)

    async def test_retry_then_review_no_penalty(self):
        store.configure(
            store.Config(
                api_base="https://example.org",
                model="model",
                captcha="off",
                level="medium",
                ai_failure="retry",
                retries=1,
                penalty="block",
            )
        )
        await relay.receive(make_message("广告检测"))
        fake = AsyncMock()
        fake.defaults = None
        fake.send_message.return_value = SimpleNamespace(message_id=2)
        with patch.object(moderation, "request", side_effect=TimeoutError()):
            for expected in ("queued", "held"):
                item = store.first("SELECT * FROM inbox")
                store.run("UPDATE inbox SET status='checking'")
                await relay.deliver(item, fake)
                row = store.first("SELECT * FROM inbox")
                self.assertEqual(row["status"], expected)
                self.assertEqual(row["tries"], 1)
        self.assertFalse(store.first("SELECT 1 FROM contacts WHERE strikes>0"))
        self.assertEqual(row["category"], "待人工审核")

    async def test_parallel_fifo(self):
        bot.ADMIN_ID = 99
        relay.app = SimpleNamespace(running=True, bot=AsyncMock())
        store.cfg.parallel = 2
        for i, uid in enumerate([42, 42, 43]):
            store.run("INSERT INTO inbox(uid,mid,status) VALUES(?,?,'queued')", uid, i)
        order = []
        both = asyncio.Event()

        async def test_delivery(item, tg):
            order.append(item["mid"])
            if item["uid"] == 43:
                both.set()
            await both.wait()
            store.run("UPDATE inbox SET status='done' WHERE mid=?", item["mid"])

        with patch.object(relay, "deliver", test_delivery):
            worker = asyncio.create_task(relay.worker())
            try:
                async with asyncio.timeout(3):
                    while len(order) < 3:
                        await asyncio.sleep(0.01)
                self.assertEqual(order, [0, 2, 1])
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_repeat_penalty_and_burst(self):
        cfg = store.Config(
            captcha="off",
            level="light",
            repeat_ads=True,
            penalty="mute",
            strikes=2,
            burst=1,
        )
        store.configure(cfg)
        text = "免费领取活动福利加群"
        store.run(
            "INSERT INTO reviews(uid,mid,created_at,fingerprint) VALUES(77,11,?,?)",
            bot.now(),
            moderation.fingerprint(text),
        )
        self.assertEqual((await moderation.inspect(cfg, text)).category, "重复广告")
        relay.penalize(42, cfg)
        self.assertFalse(relay.muted(42))
        relay.penalize(42, cfg)
        self.assertTrue(relay.muted(42))
        store.run("UPDATE contacts SET muted_until=0")
        await relay.receive(make_message())
        with patch.object(Message, "reply_text", new_callable=AsyncMock) as reply:
            await relay.receive(make_message(mid=10))
            reply.assert_awaited_once()
        self.assertEqual(store.first("SELECT count(*) n FROM inbox")["n"], 1)

    async def test_cf_outage_fallback_one_time(self):
        store.configure(store.Config(cf_fallback=True, captcha="turnstile"))
        store.run("INSERT INTO challenges VALUES('one',42,?)", time.time() + 60)
        store.run("INSERT INTO cf_prompts(nonce,uid,mid) VALUES('one',42,99)")
        fake = AsyncMock()
        body = {"initData": "fixture", "nonce": "one", "token": "tok"}
        with (
            patch.object(relay, "identity", return_value=42),
            patch.object(relay, "client", return_value=fake),
            patch.object(relay, "siteverify", side_effect=httpx.ReadTimeout("cf")),
        ):
            self.assertTrue((await relay.turnstile(body))["fallback"])
            self.assertTrue(relay.local_fallback(42))
            self.assertFalse(bot.is_verified(42))
            with self.assertRaises(ValueError):
                await relay.turnstile(body)
        fake.send_message.assert_awaited_once()
        fake.delete_message.assert_awaited_once_with(42, 99)

    async def test_remote_encrypted_upload(self):
        from urllib.parse import urlsplit

        store.cfg.remote_url = "https://dav.example/backups"
        store.cfg.remote_user = "test"
        store.cfg.remote_secret = "secret"
        path = store.backup()
        for mode in ("webdav", "s3"):
            store.cfg.remote = mode

            def accept(request, mode=mode):
                self.assertEqual(request.method, "PUT")
                self.assertNotIn("secret", request.headers["authorization"])
                self.assertEqual(
                    store.cipher.decrypt(request.content), path.read_bytes()
                )
                self.assertTrue(
                    request.headers["authorization"].startswith(
                        "Basic " if mode == "webdav" else "AWS4-HMAC-SHA256 "
                    )
                )
                return httpx.Response(201)

            client = httpx.AsyncClient(transport=httpx.MockTransport(accept))
            with (
                patch.object(httpx, "AsyncClient", return_value=client),
                patch.object(
                    moderation,
                    "endpoint",
                    return_value=(
                        httpx.URL("https://1.1.1.1/upload"),
                        urlsplit(store.cfg.remote_url),
                    ),
                ),
            ):
                await operations.upload(path)

    async def test_myid(self):
        msg = AsyncMock()
        await bot.myid(
            SimpleNamespace(
                effective_user=SimpleNamespace(id=42), effective_message=msg
            ),
            None,
        )
        msg.reply_text.assert_awaited_once_with(
            "你的 Telegram ID：<code>42</code>", parse_mode="HTML"
        )

    async def test_real_dispatch_with_local_bot_api(self):
        from telegram import Update
        from telegram.request import HTTPXRequest

        me = {"id": 99, "is_bot": True, "first_name": "Relay", "username": "relay_bot"}
        calls = []

        async def local_api(self, url, method, request_data=None, **kwargs):
            action = url.rsplit("/", 1)[-1].lower()
            p = request_data.parameters if request_data else {}
            if action == "getme":
                result = me
            elif action == "getmycommands":
                result = next(
                    payload["commands"]
                    for name, payload in reversed(calls)
                    if name == "setmycommands"
                )
            elif action == "getwebhookinfo":
                result = {
                    "url": "",
                    "has_custom_certificate": False,
                    "pending_update_count": 0,
                }
            elif action == "getupdates":
                await asyncio.sleep(0.05)
                result = []
            elif action == "sendmessage":
                result = {
                    "message_id": len(calls) + 1,
                    "date": int(time.time()),
                    "chat": {"id": p["chat_id"], "type": "private"},
                    "from": me,
                    "text": p["text"],
                }
            else:
                result = True
            calls.append((action, p))
            return 200, json.dumps({"ok": True, "result": result}).encode()

        store.put("token", secrets.token_urlsafe(25))
        store.cfg.captcha = "add3"

        async def dispatch(data):
            await relay.app.process_update(
                Update.de_json({"update_id": len(calls) + 1, **data}, relay.app.bot)
            )

        with patch.object(HTTPXRequest, "do_request", local_api):
            try:
                await relay.restart()
                self.assertEqual(relay.state, "待绑定")
                self.assertTrue(store.get("commands")["ok"])
                self.assertEqual(store.get("synced_admin"), 0)
                plain = make_message().to_dict()
                await dispatch(
                    {
                        "message": {
                            **plain,
                            "text": "/start myid",
                            "entities": [
                                {"offset": 0, "length": 6, "type": "bot_command"}
                            ],
                        }
                    }
                )
                self.assertIn("<code>42</code>", calls[-1][1]["text"])
                self.assertFalse(store.get("admin"))
                calls.clear()
                await dispatch({"message": plain})
                self.assertFalse(store.first("SELECT 1 FROM users"))
                await dispatch(
                    {
                        "message": {
                            **plain,
                            "text": "/myid",
                            "entities": [
                                {"offset": 0, "length": 5, "type": "bot_command"}
                            ],
                        }
                    }
                )
                self.assertTrue(any("42" in p.get("text", "") for _, p in calls))
                store.put("admin", 456)
                await relay.restart()
                self.assertEqual(relay.state, "运行中")
                self.assertEqual(store.get("synced_admin"), 456)
                self.assertTrue(store.get("commands")["ok"])
                await dispatch({"message": plain})
                self.assertEqual(
                    store.first("SELECT status FROM inbox")["status"], "waiting"
                )
                answer = bot.get_user_status(42)["challenge_answer"]
                await dispatch(
                    {
                        "callback_query": {
                            "id": "q",
                            "from": plain["from"],
                            "chat_instance": "1",
                            "message": {**plain, "from": me},
                            "data": "verify:42:" + answer,
                        }
                    }
                )
                self.assertEqual(
                    store.first("SELECT status FROM inbox")["status"], "queued"
                )
                task = asyncio.create_task(relay.worker())
                try:
                    async with asyncio.timeout(3):
                        while not any(a == "setmessagereaction" for a, p in calls):
                            await asyncio.sleep(0.02)
                    self.assertTrue(
                        any(
                            a == "sendmessage"
                            and p["chat_id"] == 456
                            and plain["text"] in p["text"]
                            for a, p in calls
                        )
                    )
                    self.assertEqual(
                        store.first("SELECT delivery_status FROM messages")[
                            "delivery_status"
                        ],
                        "delivered",
                    )
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            finally:
                await relay.stop()
