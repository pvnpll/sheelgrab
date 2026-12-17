"""Private, asynchronous production reports. No dependency on the installed skill."""

import base64
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from google.api_core.exceptions import NotFound, PreconditionFailed
from mcp.server.fastmcp import Image

from cloud import digest

LOG = logging.getLogger("sheelgrab")
SLOT = threading.BoundedSemaphore(1)
PAGE = 8000


def mode():
    return os.getenv("REEL_ANALYSIS", "light")


def record(store, user, reel):
    return store.bucket.blob(f"inbox/{user}/{reel}.analysis")


def write(blob, data, generation):
    blob.metadata = {"status": data["status"]}
    blob.upload_from_string(
        json.dumps(data, ensure_ascii=False),
        content_type="application/json",
        if_generation_match=generation,
        timeout=30,
    )


def queue(backend, store, user, reel, account):
    if mode() not in ("light", "full"):
        return False
    blob = record(store, user, reel)
    try:
        write(blob, {"status": "queued", "created": int(time.time())}, 0)
    except PreconditionFailed:
        blob.reload(timeout=10)
        if (blob.metadata or {}).get("status") in ("ready", "failed"):
            return False
    if reel not in store.items(user) or not store.get("enabled", user):
        try:
            blob.delete(if_generation_match=blob.generation)
        except (NotFound, PreconditionFailed):
            pass
        return False
    try:
        backend.enqueue(
            {
                "id": "analysis-" + digest(user + ":" + reel),
                "analysis": reel,
                "owner": user,
                "account": account,
            }
        )
    except Exception:  # Queue API error. Keep the original DM delivery independent.
        try:
            write(blob, {"status": "failed"}, blob.generation)
        except (PreconditionFailed, NotFound):
            pass
        raise
    return True


def analyze(source, folder, profile):
    from PIL import Image as Pillow

    out = folder / "report"
    cmd = [
        sys.executable,
        "-m",
        "rea_video",
        "--lang",
        "en",
        "decompose",
        str(source),
        "-o",
        str(out),
        "--no-vlm",
    ]
    if profile == "light":
        cmd += ["--no-stems", "--no-asr", "--no-speakers", "--no-ocr"]
    # Do not pass bot credentials or external model keys to the analyzer.
    env = {
        "HOME": str(folder),
        "PATH": os.environ["PATH"],
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "REA_VIDEO_MODELS": "/tmp/sheelgrab-models",
    }
    subprocess.run(
        cmd,
        env=env,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=640,
    )
    sections = {
        "report": (out / "report.md").read_text(encoding="utf-8"),
        "overview": (out / "VIDEO.md").read_text(encoding="utf-8"),
    }
    for path in sorted((out / "video").rglob("*.md")):
        sections[path.relative_to(out / "video").with_suffix("").as_posix()] = (
            path.read_text(encoding="utf-8")
        )
    images = {}
    for key, name in (("storyboard", "storyboard.jpg"), ("audio", "audio.png")):
        if (out / name).is_file():
            with Pillow.open(out / name) as img:
                img.thumbnail((1440, 1920))
                buf = io.BytesIO()
                img.convert("RGB").save(buf, format="JPEG", quality=82)
                images[key] = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "status": "ready",
        "profile": profile,
        "sections": sections,
        "images": images,
    }


def process(store, job):
    user, reel = job["owner"], job["analysis"]
    if reel not in store.items(user) or not store.get("enabled", user):
        return
    blob = record(store, user, reel)
    try:
        blob.reload(timeout=10)
        generation = blob.generation
        if (blob.metadata or {}).get("status") in ("ready", "failed"):
            return
        if (
            json.loads(
                blob.download_as_text(if_generation_match=generation, timeout=20)
            )["status"]
            != "queued"
        ):
            return
        if not SLOT.acquire(blocking=False):
            raise RuntimeError("Analysis busy, retry later")
        try:
            with TemporaryDirectory(prefix="sheelgrab-analysis-") as tmp:
                folder = Path(tmp)
                src = folder / "reel.mp4"
                store.bucket.blob(f"inbox/{user}/{reel}.mp4").download_to_filename(
                    str(src), timeout=75
                )
                try:
                    result = analyze(src, folder, mode())
                except (
                    OSError,
                    subprocess.SubprocessError,
                    ValueError,
                    ImportError,
                ) as exc:
                    LOG.warning("Reel analysis failed (%s)", type(exc).__name__)
                    result = {"status": "failed"}
        finally:
            SLOT.release()
        # A disconnect deletes the queued object. Never recreate it after processing.
        if store.get("enabled", user) and reel in store.items(user):
            write(blob, result, generation)
    except (NotFound, PreconditionFailed):
        return


def read(store, user, reel, section, offset):
    items = store.items(user)
    if reel == "latest" and items:
        reel = items[0]
    if reel not in items:
        return "Reel unavailable."
    blob = record(store, user, reel)
    try:
        blob.reload(timeout=10)
        data = json.loads(
            blob.download_as_text(if_generation_match=blob.generation, timeout=20)
        )
    except (NotFound, PreconditionFailed):
        return "No saved analysis. Inspect reel_frames and reel_audio."
    if data["status"] != "ready":
        status = data["status"]
        if status == "queued" and time.time() - data["created"] > 1800:
            status = "delayed"
        return (
            f"Analysis {status}. Use reel_frames and reel_audio for immediate review."
        )
    sections = data["sections"]
    if section in data["images"]:
        return Image(data=base64.b64decode(data["images"][section]), format="jpeg")
    available = list(sections) + list(data["images"])
    if section not in sections:
        return {"available": available}
    text = sections[section]
    if not 0 <= offset < len(text):
        return "Page unavailable."
    return {
        "profile": data["profile"],
        "available": available,
        "section": section,
        "text": text[offset : offset + PAGE],
        "next_offset": offset + PAGE if offset + PAGE < len(text) else None,
    }
