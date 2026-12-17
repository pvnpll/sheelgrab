"""Create a private shot breakdown with rea-video and Sheelgrab's source handling."""

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

if __package__:
    from . import read
else:
    import read


def select(source, folder, start, end):
    video, origin, duration, stop, _ = read.resolve_media(source, folder, start, end)
    # Keep original pixels and encoding evidence whenever possible.
    if start != origin or stop < origin + duration:
        clip = folder / "selection.mp4"
        read.run(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-ss",
            str(start - origin),
            "-i",
            video,
            "-t",
            str(stop - start),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-crf",
            "14",
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            clip,
            timeout=3600,
        )
        video = clip
    return {
        "video": str(video),
        "start": start,
        "end": stop,
        "report_time_offset_seconds": start,
        "section_requested": bool(start or end is not None),
    }


def main(argv=None):
    read.desktop_path()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument(
        "-o", "--out", required=True, type=Path, help="New private output folder"
    )
    parser.add_argument("--start", type=read.timestamp, default=0)
    parser.add_argument("--end", type=read.timestamp)
    parser.add_argument("--lang", choices=("en", "zh"), default="en")
    parser.add_argument("--engine", help="Target model for remake planning")
    parser.add_argument("--ocr-lang", choices=("en", "zh", "ja", "ko"))
    parser.add_argument(
        "--asr-lang", choices=("auto", "bn", "en", "zh", "ko", "ja", "yue")
    )
    parser.add_argument(
        "--vlm",
        action="store_true",
        help="Send media to configured model provider. May incur charges.",
    )
    parser.add_argument(
        "--light",
        action="store_true",
        help="Skip OCR, speech models and audio separation",
    )
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Stage input for interactive survey before decompose",
    )
    args = parser.parse_args(argv)
    if not importlib.util.find_spec("rea_video"):
        parser.error(
            "Install the breakdown engine with python3 -m pip install -r requirements-breakdown.txt"
        )
    read.validate_range(args.start, args.end)
    out = args.out.resolve()
    if out.exists():
        parser.error("Choose a new output folder to avoid replacing an earlier report.")
    out.mkdir(parents=True, mode=0o700)
    selection = select(args.source, out, args.start, args.end)
    (out / "selection.json").write_text(
        json.dumps(selection, indent=2), encoding="utf-8"
    )
    cmd = [sys.executable, "-m", "rea_video", "--lang", args.lang]
    flags = ["--vlm" if args.vlm else "--no-vlm"]
    if args.light:
        flags.extend(["--no-stems", "--no-ocr", "--no-asr", "--no-speakers"])
    for key in ("engine", "ocr_lang", "asr_lang"):
        if value := getattr(args, key):
            flags.extend(["--" + key.replace("_", "-"), value])
    decompose = [*cmd, "decompose", selection["video"], "-o", str(out), *flags]
    if args.prepare_only:
        print(
            json.dumps(
                {
                    **selection,
                    "survey": [
                        *cmd,
                        "survey",
                        selection["video"],
                        "-o",
                        str(out),
                        flags[0],
                    ],
                    "decompose": decompose,
                },
                indent=2,
            )
        )
        return
    subprocess.run(decompose, check=True)
    subprocess.run([*cmd, "summary", str(out / "breakdown.json")], check=True)
    subprocess.run([*cmd, "review", str(out)], check=True)
    print(
        f"Report folder: {out}\nAdd {args.start} seconds to report times for source timestamps."
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Breakdown failed: {exc}")
