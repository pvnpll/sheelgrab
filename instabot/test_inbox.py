import base64
import hashlib
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound, PreconditionFailed

import inbox


class Blob:
    def __init__(self, bucket, name):
        self.name = name
        self.bucket = bucket
        self.generation = 1
        self.metadata = bucket.meta.get(name)

    def reload(self, **kwargs):
        if self.name not in self.bucket:
            raise NotFound("missing")

    def upload_from_string(self, data, **kwargs):
        if kwargs.get("if_generation_match") == 0 and self.name in self.bucket:
            raise PreconditionFailed("exists")
        if kwargs.get("if_generation_match") and self.name not in self.bucket:
            raise PreconditionFailed("deleted")
        self.bucket.meta[self.name] = self.metadata
        self.bucket[self.name] = data

    def download_as_text(self, **kwargs):
        return self.bucket[self.name]

    def delete(self, **kwargs):
        del self.bucket[self.name]

    def upload_from_filename(self, path, **kwargs):
        self.upload_from_string(Path(path).read_bytes(), **kwargs)
        self.bucket.meta[self.name] = self.metadata

    def download_to_filename(self, path, **kwargs):
        Path(path).write_bytes(self.bucket[self.name])


class Bucket(dict):
    def __init__(self):
        super().__init__()
        self.meta = {}

    def blob(self, name):
        return Blob(self, name)

    def list_blobs(self, prefix, fields=None):
        return [self.blob(k) for k in self if k.startswith(prefix)]


class InboxTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, IG_ACCOUNT_ID="42"))
        self.backend = SimpleNamespace(bucket=Bucket(), key="test")
        self.store = inbox.Store(self.backend)
        self.user = inbox.owner(self.backend, "73")
        self.other = inbox.owner(self.backend, "74")
        self.base = "https://example.org"
        app = FastAPI()
        inbox.mount(app, lambda: self.backend, self.base)
        self.client = self.enterContext(
            TestClient(app, base_url=self.base, follow_redirects=False)
        )

    def test_dm_commands_and_expiry(self):
        import bot
        from test_bot import Fake, event

        backend = Fake()
        backend.bucket = self.backend.bucket
        backend.key = self.backend.key
        with patch.dict(os.environ, AI_INBOX="1"), patch.object(bot, "reply") as reply:

            def send(command):
                msg = event({"mid": command, "text": command})
                job = next(bot.jobs(msg, "42", int(time.time())))
                bot.process(job, backend)
                return reply.call_args.args[1]

            code = send("connect").split(" is ")[1].split(".")[0]
            self.assertEqual(self.store.get("pair", code)["user"], self.user)
            with patch("time.time", return_value=time.time() + 301):
                self.assertIsNone(self.store.get("pair", code))
            self.assertIn("cleared", send("disconnect"))
            self.assertFalse(self.store.get("pending", self.user))

    def test_client_migration_does_not_move_access(self):
        provider = inbox.Provider(lambda: self.backend, self.base)
        cb = "https://chatgpt.com/connector/oauth/sample"
        opts = {"redirect_uris": [cb], "token_endpoint_auth_method": "none"}
        registration = self.client.post("/register", json=opts).json()
        cid = registration["client_id"]
        with patch.dict(os.environ, IG_ACCOUNT_ID="99"):
            self.assertEqual(provider.lookup_client(cid).client_id, cid)
        legacy = provider.clients().get("client", cid, True)
        self.store.put("client", cid, legacy, 300)
        self.store.put("access", "old-token", {"subject": self.user}, 300)
        with patch.dict(os.environ, IG_ACCOUNT_ID="99", PREVIOUS_IG_ACCOUNT_ID=""):
            self.assertIsNone(provider.lookup_client(cid))
            with patch.dict(os.environ, PREVIOUS_IG_ACCOUNT_ID="42"):
                self.assertEqual(provider.lookup_client(cid).client_id, cid)
                self.assertIsNone(provider.store().get("access", "old-token"))
                self.assertIsNone(provider.lookup_client("unknown"))
            self.assertEqual(provider.lookup_client(cid).client_id, cid)
            self.assertIsNone(
                inbox.Provider(
                    lambda: self.backend, "https://other.example"
                ).lookup_client(cid)
            )

    def test_chatgpt_callbacks(self):
        root = "/.well-known/oauth-protected-resource"
        self.assertEqual(
            self.client.get(root).json(), self.client.get(root + "/mcp").json()
        )
        self.assertTrue(
            inbox.allowed("https://chatgpt.com/connector_platform_oauth_redirect")
        )
        prefix = "https://chatgpt.com/connector/oauth/"
        for uri in (
            prefix,
            prefix + "id/extra",
            prefix + "id?next=other",
            prefix + "id#other",
            prefix.replace(".com/", ".com.example.org/") + "id",
        ):
            self.assertFalse(inbox.allowed(uri))

    def test_reject_untrusted_redirect(self):
        result = self.client.post(
            "/register", json={"redirect_uris": ["https://example.com/callback"]}
        )
        self.assertEqual(result.status_code, 400)

    def test_pair_and_read(self):
        self.pair_and_read("https://chatgpt.com/connector/oauth/test-ID_123")

    def test_antigravity_local(self):
        self.pair_and_read("https://antigravity.google/oauth-callback")

    def test_antigravity_remote(self):
        self.pair_and_read("https://antigravity.google.com/oauth/callback")

    def test_antigravity_exact_redirects(self):
        for uri in (
            "https://antigravity.google.example.org/oauth-callback",
            "https://antigravity.google/oauth-callback?next=elsewhere",
            "https://antigravity.google.com/oauth/callback/extra",
        ):
            result = self.client.post("/register", json={"redirect_uris": [uri]})
            self.assertEqual(result.status_code, 400)

    def pair_and_read(self, cb):
        c = self.client
        self.assertEqual(c.post("/mcp").status_code, 401)
        self.assertEqual(
            c.get("/.well-known/oauth-protected-resource/mcp").status_code, 200
        )
        opts = {"redirect_uris": [cb], "token_endpoint_auth_method": "none"}
        reg = c.post("/register", json=opts)
        self.assertEqual(reg.status_code, 201, reg.text)
        client_id = reg.json()["client_id"]
        verifier = "z" * 64
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        auth = c.get(
            "/authorize",
            params={
                "client_id": client_id,
                "redirect_uri": cb,
                "response_type": "code",
                "state": "test",
                "code_challenge_method": "S256",
                "code_challenge": challenge,
                "scope": inbox.SCOPE,
                "resource": self.base + "/mcp",
            },
        )
        self.assertIn(auth.status_code, [302, 303, 307], auth.text)
        flow = auth.headers["location"]
        page = c.get(flow)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["referrer-policy"], "strict-origin")
        for origin in ("null", "https://other.example"):
            self.assertEqual(
                c.post(
                    flow, headers={"origin": origin}, data={"code": "invalid"}
                ).status_code,
                403,
            )
        code = self.store.command(self.user, "connect").split(" is ")[1].split(".")[0]
        result = c.post(flow, headers={"origin": self.base}, data={"code": code})
        self.assertEqual(result.status_code, 303, result.text)
        self.assertEqual(result.headers["referrer-policy"], "no-referrer")
        self.assertFalse(self.store.get("pair", code))
        grant = parse_qs(urlsplit(result.headers["location"]).query)["code"][0]
        data = {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "redirect_uri": cb,
            "code": grant,
            "code_verifier": verifier,
        }
        token = c.post("/token", data=data)
        self.assertEqual(token.status_code, 200, token.text)
        self.assertEqual(c.post("/token", data=data).status_code, 400)
        headers = {
            "Authorization": "Bearer " + token.json()["access_token"],
            "Accept": "application/json, text/event-stream",
        }

        def call(name, **args):
            return c.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )

        stamp = int(time.time())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=blue:s=120x160",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440",
                    "-t",
                    "2",
                    str(path),
                ],
                check=True,
            )
            self.assertFalse(self.store.save(self.other, "other", stamp, path))
            self.store.put("enabled", self.other, {"epoch": "other"}, 300)
            self.store.save(self.other, "other", stamp, path)
            self.store.save(self.user, "expired", stamp - 8 * 86400, path)
            self.assertTrue(self.store.save(self.user, "mine", stamp, path))
        with patch.object(
            Blob,
            "download_to_filename",
            side_effect=AssertionError("unexpected download"),
        ):
            reels = call("list_reels")
        blocks = reels.json()["result"]["content"]
        import json

        row = json.loads(blocks[0]["text"])
        self.assertEqual(row["duration_seconds"], 2)
        self.assertIn("IST", row["sent_ist"])
        import reel_analysis

        key = row["reel"]
        self.assertIn("unavailable", call("reel_breakdown", reel=f"{stamp}-other").text)
        reel_analysis.write(
            reel_analysis.record(self.store, self.user, key),
            {
                "status": "ready",
                "profile": "light",
                "sections": {"overview": "Saved shot evidence"},
                "images": {"storyboard": blocks[1]["data"]},
            },
            0,
        )
        self.assertIn("Saved shot evidence", call("reel_breakdown").text)
        self.assertIn("ready", call("list_reels", include_covers=False).text)
        self.assertEqual(
            call("reel_breakdown", section="storyboard").json()["result"]["content"][0][
                "type"
            ],
            "image",
        )
        self.assertEqual(row["number"], 1)
        self.assertEqual(blocks[1]["mimeType"], "image/jpeg")
        self.assertLessEqual(len(blocks[1]["data"]), 7200)
        self.assertEqual(
            len(call("list_reels", include_covers=False).json()["result"]["content"]), 1
        )
        self.backend.bucket.meta.clear()
        self.assertEqual(
            call("list_reels").json()["result"]["content"][1]["type"], "image"
        )
        self.assertIn("No more", call("list_reels", offset=1).text)
        self.assertIn("mine", reels.text, reels.text[:500])
        self.assertNotIn("other", reels.text)
        self.assertNotIn("expired", reels.text)
        self.assertIn("unavailable", call("reel_frames", reel=f"{stamp}-other").text)
        for name, kind in [("reel_frames", "image"), ("reel_audio", "audio")]:
            response = call(name)
            self.assertIn(
                kind,
                [x["type"] for x in response.json()["result"]["content"]],
                response.text[:300],
            )
        self.store.command(self.user, "disconnect")
        self.assertEqual(call("list_reels").status_code, 401)
        self.assertEqual(self.store.items(self.user), [])
        self.assertEqual(len(self.store.items(self.other)), 1)
