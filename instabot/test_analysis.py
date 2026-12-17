import importlib.util
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
import inbox
import reel_analysis as analysis
from test_bot import Fake
from test_inbox import Bucket


class Reports(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ, IG_ACCOUNT_ID="42", AI_INBOX="1", REEL_ANALYSIS="light"
            )
        )
        self.backend = Fake()
        self.backend.bucket = Bucket()
        self.backend.key = "test"
        self.store = inbox.Store(self.backend)
        self.user = inbox.owner(self.backend, "73")
        self.store.put("enabled", self.user, {"epoch": "ok"}, 300)
        self.stamp = int(time.time())
        self.key = f"{self.stamp}-mine"
        self.reply = self.enterContext(patch.object(bot, "reply"))
        self.job = {
            "id": "mine",
            "time": self.stamp,
            "account": "42",
            "sender": "73",
            "url": "https://www.instagram.com/reel/abcdefgh/",
        }

        def fixture(job, folder):
            path = folder / "video.mp4"
            path.write_bytes(b"fixture")
            return path, False

        self.enterContext(patch.object(bot, "retrieve_job", side_effect=fixture))
        self.enterContext(patch.object(inbox, "preview_metadata", return_value={}))

    def send(self):
        bot.process(self.job, self.backend)
        return [job for job, _ in self.backend.queue if "analysis" in job]

    def test_auto_private_and_idempotent(self):
        (task,) = self.send()
        self.assertNotIn("sender", task)
        self.assertNotIn("url", task)
        self.assertIn(
            "queued", analysis.read(self.store, self.user, "latest", "overview", 0)
        )
        result = {
            "status": "ready",
            "profile": "light",
            "sections": {"overview": "x" * 8001},
            "images": {},
        }
        with patch.object(analysis, "analyze", return_value=result) as run:
            bot.process(task, self.backend)
            bot.process(task, self.backend)
            run.assert_called_once()
        self.reply.assert_called_once()
        self.assertEqual(
            analysis.read(self.store, self.user, "latest", "overview", 0)[
                "next_offset"
            ],
            8000,
        )
        self.assertEqual(
            analysis.read(self.store, self.user, self.key, "overview", 8000)["text"],
            "x",
        )
        self.assertIn(
            "unavailable", analysis.read(self.store, "other", self.key, "overview", 0)
        )
        self.store.command(self.user, "disconnect")
        self.assertFalse(any(k.startswith("inbox/") for k in self.backend.bucket))

    def test_unpaired(self):
        self.store.command(self.user, "disconnect")
        self.assertEqual(self.send(), [])
        self.reply.assert_called_once()

    def test_disconnect_during_worker(self):
        (task,) = self.send()
        with patch.object(
            analysis,
            "analyze",
            side_effect=lambda *_: self.store.command(self.user, "disconnect"),
        ):
            bot.process(task, self.backend)
        self.assertFalse(any(k.startswith("inbox/") for k in self.backend.bucket))

    def test_failure_does_not_send_another_dm(self):
        (task,) = self.send()
        with patch.object(analysis, "analyze", side_effect=ValueError):
            bot.process(task, self.backend)
        self.assertIn(
            "failed", analysis.read(self.store, self.user, "latest", "overview", 0)
        )
        self.reply.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec("rea_video"), "engine missing")
    def test_engine(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "clip.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=blue:s=96x96:d=3",
                    "-c:v",
                    "libx264",
                    path,
                ],
                check=True,
            )
            data = analysis.analyze(path, Path(folder), "light")
            self.assertIn("storyboard", data["images"])
            self.assertIn("videomd:", data["sections"]["overview"])
            self.assertTrue(data["sections"]["report"])

    def test_enqueue_error_keeps_download(self):
        enqueue = self.backend.enqueue

        def fail_only_analysis(job, delay=0):
            if job.get("analysis"):
                raise OSError()
            enqueue(job, delay)

        self.backend.enqueue = fail_only_analysis
        self.assertEqual(self.send(), [])
        self.reply.assert_called_once()
        self.assertIn(
            "failed", analysis.read(self.store, self.user, "latest", "overview", 0)
        )

    def test_dedicated_queue(self):
        from unittest.mock import MagicMock

        from cloud import Cloud

        backend = Cloud.__new__(Cloud)
        backend.queue = "projects/test/locations/region/queues/sheelgrab"
        backend.endpoint = "https://example.org/task"
        backend.key = "test"
        backend.session = MagicMock()
        with patch.dict(os.environ, SEPARATE_ANALYSIS_QUEUE="1"):
            backend.enqueue({"id": "analysis-test", "analysis": "mine"})
            call = backend.session.post.call_args
            self.assertTrue(call.args[0].endswith("/sheelgrab-analysis/tasks"))
            self.assertIn(
                "/sheelgrab-analysis/tasks/", call.kwargs["json"]["task"]["name"]
            )
            backend.enqueue({"id": "download"})
            self.assertTrue(
                backend.session.post.call_args.args[0].endswith("/sheelgrab/tasks")
            )
