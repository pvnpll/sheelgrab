import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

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


def sources(message):
    page = None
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
            links = []
            for key in ("url", "permalink"):
                link = media_url(data.get(key), True)
                if link and link not in links:
                    links.append(link)
            if links:
                direct = [x for x in links if not media_url(x)]
                pages = [x for x in links if media_url(x)]
                if direct:
                    return (direct + pages)[:2]
                if not page:
                    page = pages[0]
    if page:
        return [page]
    for url in re.findall(r'https://[^\s<>"\']+', str(message.get("text", ""))):
        link = media_url(url.rstrip(".,!?)"))
        if link:
            return [link]
    return []


def extract(message):
    return next(iter(sources(message)), "")


class SourceError(ValueError):
    """Only use fixed diagnostic labels here, never URLs or response bodies."""


def attachment(url, folder, hops=0, started=None):
    file = folder / "attachment.mp4"
    if started is None:
        started = time.monotonic()
    with httpx.stream("GET", url, timeout=20, follow_redirects=False) as resp:
        if resp.status_code in (301, 302, 303, 307, 308):
            target = urljoin(url, resp.headers.get("location", ""))
            if (
                hops >= 3
                or target == url
                or media_url(target, True) != target
                or media_url(target)
            ):
                raise SourceError("redirect_rejected")
            return attachment(target, folder, hops + 1, started)
        if resp.status_code != 200:
            raise SourceError(f"http_{resp.status_code}")
        mime = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if mime.startswith("image/"):
            raise SourceError("preview_image")
        if mime not in (
            "",
            "video/mp4",
            "video/quicktime",
            "application/octet-stream",
            "binary/octet-stream",
        ):
            raise SourceError("non_video")
        with file.open("wb") as f:
            for chunk in resp.iter_bytes(65536):
                if f.tell() + len(chunk) > LIMIT or time.monotonic() - started > 90:
                    raise SourceError("attachment_limit")
                f.write(chunk)
    with file.open("rb") as f:
        if f.read(8)[4:] != b"ftyp":
            raise SourceError("invalid_mp4")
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


def reason(error):
    if isinstance(error, SourceError):
        return str(error)
    detail = str(error).lower()
    for marker, category in (
        ("isn't available to everyone", "audience_restricted"),
        ("certain audiences", "audience_restricted"),
        ("429", "rate_limited"),
        ("too many requests", "rate_limited"),
        ("403", "access_denied"),
        ("404", "not_found"),
        ("certificate verify", "certificate_error"),
        ("timed out", "timeout"),
        ("login", "login_required"),
        ("not available", "unavailable"),
        ("requested format", "format_unavailable"),
        ("unable to extract", "extraction_error"),
    ):
        if marker in detail:
            return category
    for hint, label in (
        ("requires sign-in", "restricted"),
        ("five minutes", "duration_limit"),
        ("Output too large", "size_limit"),
        ("Instagram download failed", "public_download_failed"),
        ("No single video", "missing_media"),
        ("Missing:", "dependency_missing"),
    ):
        if hint in str(error):
            return label
    return type(error).__name__


def message_video(mid):
    """Ask Meta for this signed webhook's message only. Never log the message ID."""
    if not re.fullmatch(r"[a-zA-Z0-9_:=+-]{1,1024}", mid):
        return
    host = (
        "graph.facebook.com"
        if os.getenv("IG_LOGIN") == "unified"
        else "graph.instagram.com"
    )
    version = os.environ["GRAPH_VERSION"]
    try:
        response = httpx.get(
            f"https://{host}/{version}/{mid}",
            params={"fields": "attachments,shares"},
            headers={"Authorization": "Bearer " + os.environ["IG_TOKEN"]},
            timeout=8,
            follow_redirects=False,
        )
        if response.status_code != 200:
            logging.getLogger("sheelgrab").warning(
                "Message media lookup HTTP %d", response.status_code
            )
            return
        result = response.json()
        if result.get("id") != mid:
            return
        for field in ("attachments", "shares"):
            for item in (result.get(field) or {}).get("data", []):
                video = item.get("video_data") or {}
                for value in (
                    video.get("url"),
                    video.get("src"),
                    item.get("file_url"),
                    item.get("media_url"),
                    item.get("link"),
                    item.get("url"),
                ):
                    link = media_url(value, True)
                    if link and not media_url(link):
                        return link
        logging.getLogger("sheelgrab").warning("Message media lookup no_direct_video")
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as error:
        logging.getLogger("sheelgrab").warning(
            "Message media lookup %s", type(error).__name__
        )


def retrieve_job(job, folder):
    links = [job["url"]]
    if job.get("alternate"):
        links.append(job["alternate"])
    elif job.get("message_id") and media_url(job["url"]):
        direct = message_video(job["message_id"])
        if direct:
            links.insert(0, direct)
    for index, url in enumerate(links):
        target = folder / str(index)
        target.mkdir()
        try:
            return retrieve(url, target)
        except Exception as error:
            logging.getLogger("sheelgrab").warning(
                "Retrieval failed source=%s reason=%s",
                "permalink" if media_url(url) else "attachment",
                reason(error),
            )
            if index == len(links) - 1:
                raise
