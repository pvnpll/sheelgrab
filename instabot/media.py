import logging
import os
import re
import time
from html.parser import HTMLParser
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
            for key in ("video_url", "media_url", "url", "permalink"):
                link = media_url(data.get(key), True)
                if link and link not in links:
                    links.append(link)
            if links:
                direct = [x for x in links if not media_url(x)]
                pages = [x for x in links if media_url(x)]
                if direct:
                    return [direct[0], *(pages or direct[1:])[:1]]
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
        ("empty media response", "empty_media"),
        ("there is no video", "no_video"),
        ("no media returned", "missing_media"),
        ("rate-limit", "rate_limited"),
        ("http error 500", "upstream_500"),
        ("http error 502", "upstream_502"),
        ("http error 503", "upstream_503"),
        ("connection reset", "connection_reset"),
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
    log = logging.getLogger("sheelgrab")
    for field in ("attachments", "shares"):
        try:
            response = httpx.get(
                f"https://{host}/{version}/{mid}",
                params={"fields": field},
                headers={"Authorization": "Bearer " + os.environ["IG_TOKEN"]},
                timeout=8,
                follow_redirects=False,
            )
            if response.status_code != 200:
                try:
                    info = response.json().get("error", {})
                    code = info.get("code")
                    subcode = info.get("error_subcode")
                except (AttributeError, ValueError):
                    code = subcode = None
                log.warning(
                    "Message media lookup HTTP %d field=%s code=%s subcode=%s",
                    response.status_code,
                    field,
                    code if type(code) is int else "-",
                    subcode if type(subcode) is int else "-",
                )
                if response.status_code in (401, 403, 429) or code in (
                    4,
                    10,
                    17,
                    190,
                    200,
                    613,
                ):
                    return
                continue
            result = response.json()
            if result.get("id") != mid:
                log.warning("Message media lookup mismatched_message")
                return
            for item in (result.get(field) or {}).get("data", []):
                video = item.get("video_data") or {}
                for value in (
                    video.get("url"),
                    video.get("src"),
                    item.get("file_url"),
                    item.get("video_url"),
                    item.get("media_url"),
                    item.get("link"),
                    item.get("url"),
                ):
                    link = media_url(value, True)
                    if link and not media_url(link):
                        return link
            log.warning("Message media lookup no_direct_video field=%s", field)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as error:
            log.warning("Message media lookup %s field=%s", type(error).__name__, field)


class PublicVideo(HTMLParser):
    """Read explicit Open Graph video tags only, never embedded scripts."""

    url = None

    def handle_starttag(self, tag, attrs):
        if tag != "meta" or self.url:
            return
        meta = dict(attrs)
        if meta.get("property") in ("og:video", "og:video:url", "og:video:secure_url"):
            candidate = media_url(meta.get("content"), True)
            if candidate and not media_url(candidate):
                self.url = candidate


def public_video(url):
    if not url or media_url(url) != url:
        raise SourceError("invalid_permalink")
    parser = PublicVideo()
    with httpx.stream("GET", url, follow_redirects=False, timeout=10) as response:
        if response.status_code != 200:
            raise SourceError(f"http_{response.status_code}")
        if not response.headers.get("content-type", "").lower().startswith("text/html"):
            raise SourceError("non_html")
        size = 0
        for part in response.iter_bytes(32768):
            size += len(part)
            if size > 1024 * 1024:
                break
            parser.feed(part.decode("utf-8", errors="replace"))
            if parser.url:
                return parser.url
    raise SourceError("no_public_video_tag")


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
                if media_url(url) and reason(error) in {
                    "public_download_failed",
                    "empty_media",
                    "missing_media",
                    "extraction_error",
                    "format_unavailable",
                }:
                    try:
                        direct = public_video(url)
                        if direct not in links:
                            fallback = folder / "public"
                            fallback.mkdir()
                            return retrieve(direct, fallback)
                    except Exception as fallback_error:
                        logging.getLogger("sheelgrab").warning(
                            "Retrieval failed source=public_tag reason=%s",
                            reason(fallback_error),
                        )
                raise
