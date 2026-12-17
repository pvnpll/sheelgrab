import hmac
import json
import logging
import os
import re
import time
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, RedirectResponse, StreamingResponse
from google.api_core.exceptions import NotFound

from cloud import Cloud, digest, signature
import inbox
import reel_analysis
from media import media_url, reason, retrieve_job, sources

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
logger = logging.getLogger("sheelgrab")
cloud = lru_cache(maxsize=1)(Cloud)
HELP = "Share a public Instagram Reel or paste its direct link. Only send videos you have permission to download."
FAILED = "I couldn’t retrieve this video. Try pasting the public Reel link directly. Private, restricted and oversized clips may be unavailable."


def required(name):
    value = os.environ.get(name)
    if not value:
        raise HTTPException(503, "Bot configuration incomplete")
    return value


@app.get("/health")
def health():
    return {"service": "sheelgrab", "mode": "instagram-login"}


@app.get("/webhook")
def verify(request: Request):
    q = request.query_params
    if q.get("hub.mode") != "subscribe" or not hmac.compare_digest(
        q.get("hub.verify_token", "").encode(), required("VERIFY_TOKEN").encode()
    ):
        raise HTTPException(403)
    return Response(q.get("hub.challenge", ""), media_type="text/plain")


async def signed(request, header, secret):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 1024 * 1024:
            raise HTTPException(413)
    expected = signature(required(secret), raw)
    if not hmac.compare_digest(
        expected.encode(), request.headers.get(header, "").encode()
    ):
        raise HTTPException(403)
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(400) from None
    if not isinstance(data, dict):
        raise HTTPException(400)
    return data


def jobs(data, account, now):
    if data.get("object") != "instagram":
        return
    for entry in data.get("entry", []):
        if entry.get("id") != account:
            continue
        for event in entry.get("messaging", []):
            msg = event.get("message") or {}
            sender = str(event.get("sender", {}).get("id", ""))
            if (
                not msg.get("mid")
                or msg.get("is_echo")
                or msg.get("is_deleted")
                or msg.get("is_self")
                or msg.get("is_unsupported")
                or sender == account
                or not re.fullmatch("[0-9]+", sender)
                or event.get("recipient", {}).get("id") != account
            ):
                continue
            stamp = event.get("timestamp", 0)
            if not isinstance(stamp, (int, float)):
                continue
            stamp = int(stamp / 1000) if stamp > 10**11 else int(stamp)
            if not now - 23 * 3600 < stamp <= now + 300:
                continue
            command = str(msg.get("text", "")).strip().lower()
            links = sources(msg)
            url = links[0] if links else ""
            if url:
                command = ""
            elif command != "help" and command not in inbox.COMMANDS:
                continue
            yield {
                "command": command,
                "id": digest(account + ":" + msg["mid"]),
                "sender": sender,
                "url": url,
                "message_id": msg["mid"] if msg.get("attachments") and len(links) == 1 and media_url(url) else "",
                "alternate": links[1] if len(links) > 1 else "",
                "time": stamp,
                "account": account,
            }


@app.post("/webhook")
async def webhook(request: Request):
    data = await signed(request, "x-hub-signature-256", "META_APP_SECRET")
    batch = list(jobs(data, required("IG_ACCOUNT_ID"), int(time.time())))
    if batch:
        await run_in_threadpool(queue_batch, batch)
    return {"ok": True}


def queue_batch(batch):
    for job in batch:
        cloud().enqueue(job)


def reply(sender, text, link=None):
    version = required("GRAPH_VERSION")
    account = required("IG_ACCOUNT_ID")
    if not re.fullmatch(r"v\d+\.\d+", version) or not account.isdigit():
        raise ValueError("Invalid Instagram configuration")
    host = "graph.facebook.com" if os.getenv("IG_LOGIN") == "unified" else "graph.instagram.com"

    def send(message):
        return httpx.post(
            f"https://{host}/{version}/{account}/messages",
            headers={"Authorization": "Bearer " + required("IG_TOKEN")},
            json={"recipient": {"id": sender}, "message": message},
            timeout=20,
        )

    if link:
        payload = {
            "template_type": "button",
            "text": text,
            "buttons": [{"type": "web_url", "url": link, "title": "Download Reel"}],
        }
        response = send({"attachment": {"type": "template", "payload": payload}})
        # Fall back only on an explicit invalid-parameter rejection. Never replay
        # a timeout or server error that could represent a delivered message.
        if response.status_code == 400 and response.json().get("error", {}).get("code") == 100:
            response = send({"text": text + "\n" + link})
    else:
        response = send({"text": text})
    response.raise_for_status()


def process(job, backend):
    mid = job["id"]
    if job.get("analysis"):
        if (job["account"] == required("IG_ACCOUNT_ID") and os.getenv("AI_INBOX") == "1"
                and reel_analysis.mode() in ("light", "full")):
            reel_analysis.process(inbox.Store(backend), job)
        return
    if job.get("delete"):
        backend.delete(job["delete"])
        return
    if (
        job["account"] != required("IG_ACCOUNT_ID")
        or time.time() - job["time"] >= 23 * 3600
        or backend.seen(mid)
    ):
        return
    command = job.get("command")
    enabled = os.getenv("AI_INBOX") == "1"
    if enabled and command in inbox.COMMANDS:
        if backend.claim("sent-" + mid):
            text = inbox.Store(backend).command(inbox.owner(backend, job["sender"]), command)
            reply(job["sender"], text)
        return
    # Also silence fallback jobs queued by older revisions.
    if not job.get("url") and command != "help":
        return
    # One request per sender per 30-second window, including help replies.
    slot = digest(job["sender"] + ":" + str(job["time"] // 30))
    if not backend.claim("rate-" + slot, mid) and not backend.claimed_by(slot, mid):
        return
    link = None
    text = HELP
    if enabled:
        text += " DM connect to pair an AI client or disconnect to clear your inbox."
    if job["url"] and not backend.reserve(mid, int(os.getenv("DAILY_LIMIT", "30"))):
        text = "Today’s download limit has been reached. Try again after midnight in India."
    elif job["url"]:
        with TemporaryDirectory(prefix="sheelgrab-") as folder:
            try:
                video, audio = retrieve_job(job, Path(folder))
            except Exception as error:  # Each source logs a sanitized diagnostic.
                text = FAILED
                if reason(error) == "audience_restricted":
                    text = ("Instagram limits who can view this reel, so I couldn’t download it. "
                            "If you have permission, send the MP4 as a video attachment instead.")
                elif media_url(job["url"]):
                    text = ("I couldn’t download this reel from its Instagram page. "
                            "If you have permission, send the video file as a DM attachment instead.")
            else:
                link = backend.store(mid, video)
                backend.enqueue({"id": "delete-" + mid, "delete": mid}, delay=3660)
                text = (
                    "Your MP4 is ready"
                    + ("." if audio else " (no audio track).")
                    + " Anyone with this link can download it for one hour."
                )
                if enabled:
                    try:
                        store = inbox.Store(backend)
                        user = inbox.owner(backend, job["sender"])
                        if store.save(user, mid, job["time"], video):
                            text += " Saved to your AI inbox for 7 days."
                            try:
                                reel = f'{job["time"]:010d}-{mid}'
                                if reel_analysis.queue(backend, store, user, reel, job["account"]):
                                    text += " Breakdown queued for your AI client."
                            except Exception as error:
                                logger.warning("Analysis queue failed (%s)", type(error).__name__)
                    except Exception as error:
                        logger.warning("Inbox save failed (%s)", type(error).__name__)
                        text += " Could not save to AI inbox."
    if time.time() - job["time"] < 23 * 3600 and backend.claim("sent-" + mid):
        try:
            reply(job["sender"], text, link)
        except Exception as error:  # noqa: BLE001 - log type only at external service boundary
            # A timeout could mean Meta accepted the DM. Don't send it twice.
            logger.error("Unconfirmed Instagram reply (%s)", type(error).__name__)


@app.post("/task")
async def task(request: Request):
    job = await signed(request, "x-task-signature", "TASK_SECRET")
    await run_in_threadpool(process, job, cloud())
    return Response(status_code=204)


PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
           "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex, nofollow"}


def verify_download(mid, expiry, token):
    path = f"/v/{mid}/{expiry}"
    expected = signature(required("TASK_SECRET"), path.encode())[7:]
    if not re.fullmatch("[0-9a-f]{64}", mid) or not hmac.compare_digest(
        expected.encode(), token.encode()
    ):
        raise HTTPException(404)
    if expiry <= time.time() + 1:
        raise HTTPException(410, "Link expired")


@app.get("/download/{mid}/{expiry}/{token}")
def landing(mid: str, expiry: int, token: str):
    verify_download(mid, expiry, token)
    template = Path(__file__).with_name("download.html").read_text()
    return HTMLResponse(
        template.replace("__FILE__", f"/file/{mid}/{expiry}/{token}").replace("__EXPIRY__", str(expiry)),
        headers={**PRIVATE, "Content-Security-Policy": "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"},
    )


@app.get("/file/{mid}/{expiry}/{token}")
def save_mp4(mid: str, expiry: int, token: str):
    verify_download(mid, expiry, token)
    blob = cloud().bucket.blob("media/" + mid + ".mp4")
    try:
        blob.reload(timeout=10)
    except NotFound:
        raise HTTPException(410, "File expired") from None

    def chunks():
        with blob.open("rb", chunk_size=1024 * 1024, timeout=60) as source:
            while block := source.read(256 * 1024):
                yield block

    return StreamingResponse(chunks(), media_type="application/octet-stream",
        headers={**PRIVATE, "Content-Disposition": 'attachment; filename="sheelgrab.mp4"'})


@app.get("/v/{mid}/{expiry}/{token}.mp4")
def download(mid: str, expiry: int, token: str):
    verify_download(mid, expiry, token)
    return RedirectResponse(cloud().signed_download(mid, expiry), headers=PRIVATE)


if os.getenv("AI_INBOX") == "1":
    inbox.mount(app, cloud, required("BOT_URL").rstrip("/"))
