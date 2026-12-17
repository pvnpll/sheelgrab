import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.read import canonical, dependencies, prepare


class Sheelgrab(unittest.TestCase):
    def test_instagram(self):
        self.assertEqual(
            canonical("https://instagram.com/reels/Fake_01/?share=123"),
            "https://www.instagram.com/reel/Fake_01/",
        )

    def test_youtube(self):
        for path in [
            "youtu.be/abcdefghijk?x=2",
            "youtube.com/shorts/abcdefghijk",
            "m.youtube.com/watch?v=abcdefghijk&list=x",
        ]:
            self.assertEqual(
                canonical("https://" + path),
                "https://www.youtube.com/watch?v=abcdefghijk",
            )

    def test_invalid(self):
        for url in [
            "file:///video",
            "https://instagram.com.other/reel/fake1/",
            "https://name@youtube.com/watch?v=abcdefghijk",
            "https://instagram.com:8123/reel/fake1/",
            "https://youtube.com/watch",
        ]:
            with self.assertRaises(ValueError):
                canonical(url)

    def test_missing_dependencies(self):
        with patch("shutil.which", return_value=None):
            self.assertEqual(dependencies(), ["ffmpeg", "ffprobe"])

    def fixture(self, folder, audio):
        src = folder / "fixture.mp4"
        args = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=navy:s=96x160:d=1"]
        if audio:
            args += [
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-c:a",
                "aac",
            ]
        subprocess.run([*args, "-c:v", "libx264", src], check=True)
        return str(src)

    def test_sound(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            out = prepare(self.fixture(folder, True), folder, frames=2)
            self.assertTrue(Path(out["audio"]).stat().st_size > 100)
            self.assertEqual(len(out["frames"]), 2)
            self.assertTrue(Path(out["video"]).exists())

    def test_silent_and_seek(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = self.fixture(folder, False)
            out = prepare(src, folder, start=0.5, frames=1)
            self.assertNotIn("audio", out)
            self.assertIn("0.5", out["frames"])
            with self.assertRaises(ValueError):
                prepare(src, folder, start=5)


class Shorts(unittest.TestCase):
    def test_shared_short(self):
        self.assertEqual(
            canonical("https://youtube.com/shorts/C9mrcVr5qu4?si=example"),
            "https://www.youtube.com/watch?v=C9mrcVr5qu4",
        )

    def test_network_error(self):
        from scripts.read import download

        with (
            patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(
                    [], 1, stderr="Tunnel connection failed: 403 Forbidden"
                ),
            ),
            self.assertRaisesRegex(ValueError, "proxy refused.*YouTube"),
        ):
            download("https://www.youtube.com/watch?v=abcdefghijk", timeout=1)

    def test_old_runtime(self):
        from scripts.read import youtube_setup

        with (
            patch("shutil.which", side_effect=lambda name: name == "node"),
            patch("scripts.read.run", return_value="v20.7.1"),
            patch("importlib.util.find_spec", return_value=None),
        ):
            self.assertEqual(len(youtube_setup()), 2)

    def test_deno(self):
        from scripts.read import youtube_setup

        with (
            patch("shutil.which", side_effect=lambda name: name == "deno"),
            patch("scripts.read.run", return_value="deno 2.3.0"),
            patch("importlib.util.find_spec", return_value=True),
        ):
            self.assertEqual(youtube_setup(), [])


class Gemini(unittest.TestCase):
    url = "https://youtube.com/shorts/C9mrcVr5qu4?si=example"

    def test_public_short(self):
        import io
        import json

        from scripts.read import analyze_youtube

        with (
            patch.dict("os.environ", {"GEMINI_API_KEY": "example-key"}),
            patch("urllib.request.urlopen") as send,
        ):
            send.return_value = io.BytesIO(
                b'{"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"sample"}]}}]}'
            )
            result = analyze_youtube(self.url)
            request = send.call_args.args[0]
            body = json.loads(request.data)
            self.assertEqual(
                body["contents"][0]["parts"][0]["fileData"]["fileUri"],
                "https://www.youtube.com/watch?v=C9mrcVr5qu4",
            )
            self.assertNotIn("example-key", request.full_url + json.dumps(result))
            self.assertEqual(result["analysis"], "sample")
            self.assertNotIn("video", result)

    def test_refuse_non_youtube_and_missing_key(self):
        from scripts.read import analyze_youtube

        with (
            patch.dict("os.environ", {"GEMINI_API_KEY": ""}),
            patch("urllib.request.urlopen") as send,
        ):
            for source in ("https://instagram.com/reel/Fake_01/", self.url, "clip.mp4"):
                with self.assertRaises(ValueError):
                    analyze_youtube(source)
            send.assert_not_called()

    def test_quota(self):
        from urllib.error import HTTPError

        from scripts.read import analyze_youtube

        with (
            patch.dict("os.environ", {"GEMINI_API_KEY": "test"}),
            patch(
                "urllib.request.urlopen",
                side_effect=HTTPError("url", 429, "limit", {}, None),
            ),
            self.assertRaisesRegex(ValueError, "quota"),
        ):
            analyze_youtube(self.url)

    def test_empty(self):
        import io

        from scripts.read import analyze_youtube

        with (
            patch.dict("os.environ", {"GEMINI_API_KEY": "test"}),
            patch("urllib.request.urlopen", return_value=io.BytesIO(b"{}")),
            self.assertRaisesRegex(ValueError, "complete analysis"),
        ):
            analyze_youtube(self.url)


class LongVideos(unittest.TestCase):
    def test_clock(self):
        import argparse

        from scripts.read import timestamp

        self.assertEqual(timestamp("1:02:03.5"), 3723.5)
        self.assertEqual(timestamp("62:03"), 3723)
        for bad in ["-1", "1:60", "2:3:4:5", "nan"]:
            with self.assertRaises(argparse.ArgumentTypeError):
                timestamp(bad)
        for end in (10, 9):
            with self.assertRaises(ValueError):
                prepare("missing.mp4", Path("."), start=10, end=end)

    def test_full_and_selection(self):
        import wave

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = folder / "long.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=blue:s=64x64:r=2:d=303",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=duration=303:sample_rate=16000",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    src,
                ],
                check=True,
            )
            parts = prepare(str(src), folder, frames=1)["chunks"]
            self.assertEqual(
                [(p["start"], p["end"]) for p in parts], [(0, 300), (300, 303)]
            )
            self.assertIn("300.0", parts[1]["frames"])
            out = prepare(str(src), folder, start=299, end=301, frames=2)
            self.assertEqual(list(out["frames"]), ["299.0", "300.0"])
            with wave.open(out["audio"]) as wav:
                self.assertAlmostEqual(
                    wav.getnframes() / wav.getframerate(), 2, delta=0.08
                )
            self.assertEqual(
                float(
                    subprocess.check_output(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-show_entries",
                            "format=duration",
                            "-of",
                            "csv=p=0",
                            out["video"],
                        ]
                    )
                ),
                2,
            )
            self.assertTrue(src.exists())

    def test_remote_range_is_not_applied_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)

            def fetch(*args, **kwargs):
                self.assertIn("*3600-3602", args)
                self.assertIn("--force-keyframes-at-cuts", args)
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=red:s=64x64:d=2",
                        folder / "source.mp4",
                    ],
                    check=True,
                )

            with (
                patch("scripts.read.dependencies", return_value=[]),
                patch("scripts.read.download", side_effect=fetch),
            ):
                result = prepare(
                    "https://youtu.be/abcdefghijk",
                    folder,
                    start=3600,
                    end=3602,
                    frames=1,
                )
            self.assertEqual(result["seconds"], 2)
            self.assertIn("3600.0", result["frames"])
