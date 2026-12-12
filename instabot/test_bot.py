import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
from fastapi.testclient import TestClient

import bot
from cloud import Cloud, signature
from media import extract, media_url


def event(msg):
    return {
        "object": "instagram",
        "entry": [
            {
                "id": "42",
                "messaging": [
                    {
                        "sender": {"id": "73"},
                        "recipient": {"id": "42"},
                        "timestamp": int(time.time() * 1000),
                        "message": {"mid": "id1", **msg},
                    }
                ],
            }
        ],
    }


class Fake:
    def __init__(self):
        self.queue = []
        self.markers = {}
        self.deleted = []

    def enqueue(self, job, delay=0):
        self.queue.append((job, delay))

    def reserve(self, mid, limit):
        return True

    def seen(self, mid):
        return "sent-" + mid in self.markers

    def claim(self, k, owner="1"):
        if k in self.markers:
            return False
        self.markers[k] = owner
        return True

    def claimed_by(self, slot, mid):
        return self.markers["rate-" + slot] == mid

    def store(self, mid, video):
        assert video.stat().st_size > 0
        return "https://example.org/clip.mp4"

    def delete(self, mid):
        self.deleted.append(mid)


class Tests(unittest.TestCase):
    def setUp(self):
        self.backend = Fake()
        self.client = TestClient(bot.app)
        self.enterContext(
            patch.dict(
                os.environ,
                IG_ACCOUNT_ID="42",
                VERIFY_TOKEN="challenge",
                META_APP_SECRET="meta",
                TASK_SECRET="worker",
                GRAPH_VERSION="v24.0",
                IG_TOKEN="test",
            )
        )
        self.enterContext(patch.object(bot, "cloud", return_value=self.backend))
        self.post = self.enterContext(patch.object(httpx, "post"))

    def send(self, payload, task=False):
        body = json.dumps(payload).encode()
        path, key, header = (
            ("/task", "worker", "X-Task-Signature")
            if task
            else ("/webhook", "meta", "X-Hub-Signature-256")
        )
        return self.client.post(
            path, content=body, headers={header: signature(key, body)}
        ).status_code

    def test_handshake(self):
        self.assertEqual(
            self.client.get(
                "/webhook?hub.mode=subscribe&hub.verify_token=challenge&hub.challenge=999"
            ).text,
            "999",
        )
        self.assertEqual(self.client.get("/webhook").status_code, 403)
        for route in ("/task", "/webhook"):
            self.assertEqual(self.client.post(route, json={}).status_code, 403)

    def test_extraction(self):
        self.assertEqual(
            extract({"text": "Look https://instagram.com/reel/ABC_123/?si=123"}),
            "https://www.instagram.com/reel/ABC_123/",
        )
        self.assertFalse(media_url("https://instagram.com.bad.example/reel/abc123"))
        self.assertFalse(extract({"text": "https://abc.fbcdn.net/a.mp4"}))
        self.assertFalse(media_url("https://127.0.0.1/video", True))

    def test_ignore(self):
        for msg in [{"is_echo": True}, {"is_deleted": True}, {"mid": ""}]:
            self.assertEqual(self.send(event(msg)), 200)
        other = event({})
        other["entry"][0]["id"] = "43"
        self.send(other)
        self.assertFalse(self.backend.queue)

    def test_native_before_text(self):
        page = "https://www.instagram.com/reel/ABC_123/"
        cdn = "https://example.fbcdn.net/clip.mp4"
        self.assertEqual(extract({"text":page,"attachments":[
            {"type":"share","payload":{"url":page}},
            {"type":"ig_reel","payload":{"url":cdn}}]}), cdn)

    def test_lookup_field_isolation(self):
        from media import message_video
        url = "https://video.cdninstagram.com/clip.mp4"
        responses = [
            httpx.Response(500, json={"error":{"code": 1, "message":"private"}}),
            httpx.Response(200, json={"id":"id1","shares":{"data":[{"link":url}]}}),
        ]
        with patch("media.httpx.get", side_effect=responses) as lookup, self.assertLogs("sheelgrab") as logs:
            self.assertEqual(message_video("id1"), url)
        self.assertEqual([c.kwargs["params"]["fields"] for c in lookup.call_args_list], ["attachments","shares"])
        self.assertNotIn("private", str(logs.output))
        self.assertIn("code=1", str(logs.output))

    def test_no_extra_lookup_on_rate_limit(self):
        from media import message_video
        with patch("media.httpx.get", return_value=httpx.Response(429)) as lookup:
            self.assertIsNone(message_video("id1"))
            lookup.assert_called_once()

    def test_public_video_fallback(self):
        import tempfile
        from media import retrieve_job
        page = "https://www.instagram.com/reel/ABC_123/"
        html = b'<meta property="og:video" content="https://example.com/other"><meta property="og:video:secure_url" content="https://video.cdninstagram.com/v?a=1&amp;b=2">'
        with tempfile.TemporaryDirectory() as folder, patch("media.httpx.stream") as stream, patch(
            "media.retrieve", side_effect=[ValueError("Instagram download failed. empty media response"), ("clip",True)]
        ) as fetch:
            stream.return_value.__enter__.return_value = httpx.Response(200,headers={"content-type":"text/html"},content=html)
            self.assertEqual(retrieve_job({"url":page},Path(folder)), ("clip",True))
            self.assertEqual(fetch.call_args.args[0], "https://video.cdninstagram.com/v?a=1&b=2")

    def test_restricted_page_stops(self):
        from media import retrieve_job
        import tempfile
        with tempfile.TemporaryDirectory() as folder, patch("media.httpx.stream") as stream, patch(
            "media.retrieve", side_effect=ValueError("Instagram download failed. certain audiences")
        ), self.assertRaises(ValueError):
            retrieve_job({"url":"https://www.instagram.com/reel/ABC_123/"},Path(folder))
        stream.assert_not_called()

    def test_message_recovery(self):
        page = "https://www.instagram.com/reel/ABC_123/"
        cdn = "https://example.fbcdn.net/clip.mp4"
        self.send(event({"attachments":[{"type":"ig_reel","payload":{"url":page}}]}))
        data = {"id":"id1","attachments":{"data":[{"video_data":{"url":cdn}}]}}
        with patch("media.httpx.get",return_value=httpx.Response(200,json=data)), patch(
            "media.retrieve",return_value=(Path(__file__),True)) as fetch:
            self.send(self.backend.queue[0][0], True)
            self.assertEqual(fetch.call_args.args[0],cdn)

    def test_message_unavailable_keeps_permalink(self):
        page = "https://www.instagram.com/reel/ABC_123/"
        self.send(event({"attachments":[{"type":"share","payload":{"url":page}}]}))
        with patch("media.httpx.get",return_value=httpx.Response(400)), patch(
            "media.retrieve",return_value=(Path(__file__),True)) as fetch:
            self.send(self.backend.queue[0][0], True)
            self.assertEqual(fetch.call_args.args[0],page)

    def test_dual_source(self):
        url = "https://example.fbcdn.net/file?secret=private"
        page = "https://www.instagram.com/reel/ABC_123/"
        self.send(event({"attachments":[{"type":"ig_reel","payload":{"permalink":page,"url":url}}]}))
        job = self.backend.queue[0][0]
        self.assertEqual((job["url"], job["alternate"]), (url, page))
        with patch("media.retrieve", side_effect=[ValueError(url), (Path(__file__), True)]) as fetch:
            with self.assertLogs("sheelgrab") as logs:
                self.send(job, True)
        self.assertEqual([x.args[0] for x in fetch.call_args_list], [url,page])
        self.assertNotIn("private", str(logs.output))
        self.assertIn("attachment", self.post.call_args.kwargs["json"]["message"])

    def test_reject_offsite_redirect(self):
        from media import attachment, SourceError
        with patch("media.httpx.stream") as stream:
            stream.return_value.__enter__.return_value = httpx.Response(
                302,headers={"location":"https://example.org/a.mp4"})
            with self.assertRaises(SourceError):
                attachment("https://example.fbcdn.net/file",Path("."))
            stream.assert_called_once()

    def test_native(self):
        import subprocess
        import tempfile

        url = "https://example.cdninstagram.com/video"
        with tempfile.TemporaryDirectory() as d:
            video = Path(d) / "clip.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=blue:s=96x160:d=1",
                    "-c:v",
                    "libx264",
                    video,
                ],
                check=True,
            )
            response = httpx.Response(
                200, content=video.read_bytes(), headers={"Content-Type": "video/mp4"}
            )
        self.send(
            event({"attachments": [{"type": "ig_reel", "payload": {"url": url}}]})
        )
        job = self.backend.queue[0][0]
        self.assertEqual(job["url"], url)
        with patch("media.httpx.stream") as stream:
            stream.return_value.__enter__.side_effect = [
                httpx.Response(302,headers={"Location":"https://example.fbcdn.net/file"}), response]
            self.assertEqual(self.send(job, True), 204)
            self.send(job, True)
        self.post.assert_called_once()
        self.assertEqual(
            self.post.call_args.args[0], "https://graph.instagram.com/v24.0/42/messages"
        )
        message = self.post.call_args.kwargs["json"]["message"]
        payload = message["attachment"]["payload"]
        self.assertEqual(payload["template_type"], "button")
        self.assertEqual(payload["buttons"], [
            {"type": "web_url", "url": "https://example.org/clip.mp4", "title": "Download Reel"}
        ])
        self.assertNotIn("https://", payload["text"])
        cleanup, delay = self.backend.queue[1]
        self.assertGreaterEqual(delay, 3600)
        self.send(cleanup, True)
        self.assertEqual(self.backend.deleted, [job["id"]])

    def test_no_automatic_help_loop(self):
        for msg in ({}, {"text": "hello"}, {"text": bot.HELP},
                    {"text": "Share a public Instagram Reel or paste its direct https://www.instagram.com/reel/ link."},
                    {"attachments": [{"type": "share", "payload": {}}]},
                    {"is_echo": True, "text": "help"}, {"is_self": True, "text": "help"}):
            self.assertEqual(self.send(event(msg)), 200)
        self.assertFalse(self.backend.queue)
        self.send({"id": "old", "time": int(time.time()), "account": "42",
                   "sender": "73", "url": ""}, True)
        self.post.assert_not_called()

    def test_help_and_limit(self):
        self.send(event({"text":" HELP "}))
        job = self.backend.queue[0][0]
        self.send(job, True)
        self.send({**job, "id": "other"}, True)
        self.post.assert_called_once()
        self.assertEqual(
            self.post.call_args.kwargs["json"]["message"]["text"], bot.HELP
        )

    def test_template_rejection(self):
        link = "https://example.org/clip.mp4"
        self.post.side_effect = [httpx.Response(400, json={"error": {"code": 100}}), MagicMock()]
        bot.reply("123", "Ready", link)
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.post.call_args.kwargs["json"]["message"], {"text": "Ready\n" + link})

    def test_button_timeout_no_replay(self):
        self.post.side_effect = httpx.ReadTimeout("timeout")
        with self.assertRaises(httpx.ReadTimeout):
            bot.reply("123", "Ready", "https://example.org/clip.mp4")
        self.post.assert_called_once()

    def test_audience_restriction(self):
        self.send(event({"text": "https://www.instagram.com/reel/DcDvSyzqo_Y/"}))
        error = ValueError("Instagram download failed. This content isn't available to everyone: It can't be seen by certain audiences.")
        with patch("media.retrieve", side_effect=error), self.assertLogs("sheelgrab") as logs:
            self.send(self.backend.queue[0][0], True)
        self.assertIn("audience_restricted", str(logs.output))
        self.assertIn("limits who", self.post.call_args.kwargs["json"]["message"]["text"])

    def test_storage(self):
        service = Cloud.__new__(Cloud)
        service.key = "worker"
        service.bucket = MagicMock()
        service.credentials = MagicMock(valid=True, token="test")
        with patch.dict(
            os.environ,
            BOT_SERVICE_ACCOUNT="test@example.org",
            BOT_URL="https://testserver",
        ):
            url = service.store("a" * 64, "test.mp4")
            self.assertIn("/download/", url)
            self.assertFalse(url.endswith(".mp4"))
            self.backend.signed_download = MagicMock(
                return_value="https://storage.googleapis.com/example"
            )
            page = self.client.get(url, follow_redirects=False)
            self.assertEqual(page.status_code, 200)
            self.assertIn("Download MP4", page.text)
            file_url = url.replace("/download/", "/file/")
            self.assertIn(file_url.removeprefix("https://testserver"), page.text)
            self.backend.bucket = MagicMock()
            import io
            blob = self.backend.bucket.blob.return_value
            blob.open.return_value = io.BytesIO(b"video data")
            result = self.client.get(file_url)
            self.assertEqual(result.content, b"video data")
            self.assertEqual(result.headers["content-disposition"], 'attachment; filename="sheelgrab.mp4"')
            self.assertEqual(self.client.get(file_url+"x").status_code, 404)
            with patch("bot.time.time", return_value=time.time()+3601):
                self.assertEqual(self.client.get(file_url).status_code, 410)
            old = url.replace("/download/", "/v/") + ".mp4"
            self.assertEqual(self.client.get(old, follow_redirects=False).status_code, 307)
            self.assertEqual(
                self.client.get(url.replace("a" * 64, "b" * 64)).status_code, 404
            )
            with patch("bot.time.time", return_value=time.time() + 3601):
                self.assertEqual(self.client.get(url).status_code, 410)
            service.signed_download(*self.backend.signed_download.call_args.args)
        args = service.bucket.blob.return_value.generate_signed_url.call_args.kwargs
        self.assertEqual(args["response_type"], "application/octet-stream")
        self.assertEqual(args["response_disposition"], 'attachment; filename="sheelgrab.mp4"')
        self.assertAlmostEqual(
            args["expiration"].timestamp() - time.time(), 3600, delta=3
        )

    @unittest.skipUnless(
        os.getenv("PUBLIC_REEL_TEST"), "Optional live public retrieval"
    )
    def test_public(self):
        self.send(event({"text": os.environ["PUBLIC_REEL_TEST"]}))
        self.send(self.backend.queue[0][0], True)
        message = self.post.call_args.kwargs["json"]["message"]
        payload = message["attachment"]["payload"]
        self.assertEqual(payload["template_type"], "button")
        self.assertEqual(payload["buttons"], [
            {"type": "web_url", "url": "https://example.org/clip.mp4", "title": "Download Reel"}
        ])
        self.assertNotIn("https://", payload["text"])

    def test_queue_payload(self):
        import base64

        service = Cloud.__new__(Cloud)
        service.session = MagicMock()
        service.key = "worker"
        service.queue = "projects/test/locations/region/queues/sheelgrab"
        service.endpoint = "https://bot.invalid/task"
        service.session.post.return_value.status_code = 409
        service.enqueue({"id": "delete-test", "delete": "test"}, 3660)
        task = service.session.post.call_args.kwargs["json"]["task"]
        self.assertIn("scheduleTime", task)
        req = task["httpRequest"]
        payload = base64.b64decode(req["body"])
        res = self.client.post("/task", content=payload, headers=req["headers"])
        self.assertEqual(res.status_code, 204)
        self.assertEqual(self.backend.deleted, ["test"])

    def test_unsupported_attachment(self):
        self.send(
            event(
                {
                    "attachments": [
                        {
                            "type": "ig_reel",
                            "payload": {"url": "https://example.fbcdn.net/poster"},
                        }
                    ]
                }
            )
        )
        with patch("media.httpx.stream") as stream:
            stream.return_value.__enter__.return_value = httpx.Response(
                200, headers={"Content-Type": "image/jpeg"}
            )
            self.send(self.backend.queue[0][0], True)
        self.assertEqual(
            self.post.call_args.kwargs["json"]["message"]["text"], bot.FAILED
        )

    def test_timeout_wont_repeat(self):
        self.post.side_effect = httpx.ReadTimeout("test")
        self.send(event({"text": "help"}))
        with self.assertLogs("sheelgrab", level="ERROR"):
            for _ in range(2):
                self.send(self.backend.queue[0][0], True)
        self.post.assert_called_once()

    def test_switch_ignores_old_jobs_but_keeps_cleanup(self):
        self.send(event({"text": "help"}))
        old = self.backend.queue[0][0]
        with patch.dict(os.environ, IG_ACCOUNT_ID="84"):
            self.send(old, True)
            self.send({"delete": old["id"], "id": "delete-" + old["id"]}, True)
        self.post.assert_not_called()
        self.assertEqual(self.backend.deleted, [old["id"]])

    def test_deploy_rejects_wrong_account(self):
        import io
        import subscribe
        with (
            patch.dict(os.environ, PROJECT_ID="example"),
            patch("sys.argv", ["subscribe.py", "--verify-only"]),
            patch("subprocess.check_output", return_value="test") as secret,
            patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"user_id":"99"}')),
            self.assertRaisesRegex(SystemExit, "different account"),
        ):
            subscribe.main()
        self.assertIn("--secret=sheelgrab-IG-TOKEN-42", secret.call_args.args[0])

    def test_identity_preflight(self):
        import io
        import subscribe
        with (
            patch.dict(os.environ, IG_HANDLE="Example"),
            patch("sys.argv", ["subscribe.py", "--identify"]),
            patch("sys.stdin", io.StringIO("fixture")),
            patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"user_id":"42","username":"example"}')),
            patch("builtins.print") as output,
        ):
            subscribe.main()
            output.assert_called_once_with("42")

    def test_unified(self):
        import io
        import subscribe
        with (
            patch.dict(os.environ, IG_LOGIN="unified", IG_HANDLE="example"),
            patch("sys.argv", ["subscribe.py", "--identify"]),
            patch("sys.stdin", io.StringIO("fixture")),
            patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"id":"42","username":"example"}')) as get,
            patch("builtins.print") as output,
        ):
            subscribe.main()
            output.assert_called_once_with("42")
            self.assertEqual(get.call_args.args[0].full_url, "https://graph.facebook.com/v24.0/42?fields=id,username")
            bot.reply("123", "Hello")
            self.assertEqual(self.post.call_args.args[0], "https://graph.facebook.com/v24.0/42/messages")

    def test_quota_exhausted(self):
        self.send(event({"text": "https://instagram.com/reel/Example/"}))
        with patch.object(self.backend, "reserve", return_value=False), patch.object(bot,"retrieve_job") as fetch:
            self.send(self.backend.queue[0][0], True)
            fetch.assert_not_called()
            self.assertIn("midnight", self.post.call_args.kwargs["json"]["message"]["text"])

    def test_quota_race_and_retry(self):
        from google.api_core.exceptions import PreconditionFailed
        service = Cloud.__new__(Cloud)
        service.bucket = MagicMock()
        blob = service.bucket.blob.return_value
        blob.download_as_text.side_effect = ["[]", '["first"]', '["first"]']
        blob.upload_from_string.side_effect = PreconditionFailed("race")
        self.assertFalse(service.reserve("second", 1))
        self.assertTrue(service.reserve("first", 1))
        self.assertEqual(blob.upload_from_string.call_count, 1)
