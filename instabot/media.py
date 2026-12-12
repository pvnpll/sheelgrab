import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from vendor.reader import canonical, prepare

LIMIT = 100 * 1024**2


def media_url(value, attachment=False):
    if not isinstance(value, str) or len(value) > 8192:
        return
    try:
        u = urlsplit(value)
        if u.scheme != "https" or u.username is not None or u.port not in (443, None):
            return
        host = u.hostname or ""
        if host in ("instagram.com", "www.instagram.com", "m.instagram.com"):
            return canonical(value)
        if attachment and (
            host.endswith((".cdninstagram.com", ".fbcdn.net"))
            or (
                host == "lookaside.fbsbx.com"
                and u.path.startswith("/ig_messaging_cdn/")
            )
        ):
            return value
    except ValueError:
        return


def extract(message):
    for url in re.findall(r'https://[^\s<>"\']+', str(message.get("text", ""))):
        link = media_url(url.rstrip(".,!?)"))
        if link:
            return link
    for item in message.get("attachments") or []:
        if not isinstance(item, dict) or item.get("type") not in {
            "share",
            "ig_reel",
            "reel",
            "video",
            "ig_post",
        }:
            continue
        data = item.get("payload")
        if isinstance(data, dict):
            for key in ("permalink", "url"):
                link = media_url(data.get(key), True)
                if link:
                    return link
    return ""


def attachment(url, folder):
    file = folder / "attachment.mp4"
    started = time.monotonic()
    with httpx.stream("GET", url, timeout=20, follow_redirects=False) as resp:
        if resp.status_code != 200 or resp.headers.get("content-type", "").split(";")[
            0
        ] not in ("video/mp4", "application/octet-stream"):
            raise ValueError("No direct video")
        with file.open("wb") as f:
            for chunk in resp.iter_bytes(65536):
                if f.tell() + len(chunk) > LIMIT or time.monotonic() - started > 90:
                    raise ValueError("Attachment limit")
                f.write(chunk)
    with file.open("rb") as f:
        if f.read(8)[4:] != b"ftyp":
            raise ValueError("Expected MP4")
    return str(file)


def retrieve(url, folder):
    if not url or media_url(url, True) != url:
        raise ValueError("Invalid input")
    source = (
        url if url.startswith("https://www.instagram.com/") else attachment(url, folder)
    )
    result = prepare(source, folder, frames=0)
    video = Path(result["video"])
    if video.stat().st_size > LIMIT:
        raise ValueError("Output too large")
    return video, result["has_audio"]
