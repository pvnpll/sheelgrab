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
