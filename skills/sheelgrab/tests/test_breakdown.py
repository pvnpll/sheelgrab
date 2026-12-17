import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import breakdown


class Breakdown(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "source clip.mp4"
        self.out = self.root / "report"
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
                self.source,
            ],
            check=True,
        )

    def test_unmodified_full_input(self):
        result = breakdown.select(str(self.source), self.root, 0, None)
        self.assertEqual(result["video"], str(self.source))
        self.assertEqual(result["end"], 3)
        self.assertFalse(result["section_requested"])

    def test_excerpt_and_survey(self):
        with (
            patch("importlib.util.find_spec", return_value=True),
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            breakdown.main(
                [
                    str(self.source),
                    "-o",
                    str(self.out),
                    "--start",
                    "0:01",
                    "--end",
                    "0:02",
                    "--prepare-only",
                    "--light",
                ]
            )
            data = json.loads(output.getvalue())
        self.assertEqual(data["report_time_offset_seconds"], 1)
        self.assertIn("--no-vlm", data["survey"])
        self.assertIn("--no-vlm", data["decompose"])
        self.assertIn("--no-stems", data["decompose"])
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
                        data["video"],
                    ]
                )
            ),
            1,
        )
        self.assertTrue(self.source.exists())

    def test_no_overwrite(self):
        self.out.mkdir()
        with (
            patch("importlib.util.find_spec", return_value=True),
            patch("sys.stderr", new_callable=io.StringIO),
            self.assertRaises(SystemExit),
        ):
            breakdown.main([str(self.source), "-o", str(self.out)])

    @unittest.skipUnless(
        breakdown.importlib.util.find_spec("rea_video"), "optional engine missing"
    )
    def test_local_engine(self):
        breakdown.main([str(self.source), "-o", str(self.out), "--light"])
        for name in [
            "report.html",
            "report.md",
            "breakdown.json",
            "VIDEO.md",
            "storyboard.jpg",
            "review_tasks.json",
        ]:
            self.assertTrue((self.out / name).stat().st_size, name)

    @unittest.skipUnless(
        breakdown.importlib.util.find_spec("pymupdf"), "optional PDF library missing"
    )
    def test_portable_pdf(self):
        import pymupdf

        from scripts.report_pdf import export

        (self.root / "report.html").write_text(
            "<html><body><details><summary>Shot 1</summary>Opening scene</details></body></html>"
        )
        with pymupdf.open(export(self.root)) as doc:
            self.assertIn("Opening scene", doc[0].get_text())
