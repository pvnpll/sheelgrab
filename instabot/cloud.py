"""Cloud Tasks with authenticated payloads and private Cloud Storage."""

import base64
import hashlib
import hmac
import json
import os
import time
from datetime import UTC, datetime

import google.auth
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.auth.transport.requests import AuthorizedSession, Request
from google.cloud import storage


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def signature(key, body):
    return "sha256=" + hmac.new(key.encode(), body, hashlib.sha256).hexdigest()


class Cloud:
    def __init__(self):
        self.credentials, project = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        self.session = AuthorizedSession(self.credentials)
        self.bucket = storage.Client(
            project=project, credentials=self.credentials
        ).bucket(os.environ["BOT_BUCKET"])
        self.queue = (
            f"projects/{project}/locations/{os.environ['BOT_REGION']}/queues/sheelgrab"
        )
        self.key = os.environ["TASK_SECRET"]
        self.endpoint = os.environ["BOT_URL"].rstrip("/") + "/task"

    def enqueue(self, job, delay=0):
        body = json.dumps(job, separators=(",", ":")).encode()
        task = {
            "name": self.queue + "/tasks/" + job["id"],
            "dispatchDeadline": "900s",
            "httpRequest": {
                "url": self.endpoint,
                "httpMethod": "POST",
                "headers": {
                    "Content-Type": "application/json",
                    "X-Task-Signature": signature(self.key, body),
                },
                "body": base64.b64encode(body).decode(),
            },
        }
        if delay:
            task["scheduleTime"] = datetime.fromtimestamp(
                time.time() + delay, UTC
            ).isoformat()
        res = self.session.post(
            "https://cloudtasks.googleapis.com/v2/" + self.queue + "/tasks",
            json={"task": task},
            timeout=5,
        )
        if res.status_code != 409:
            res.raise_for_status()

    def claim(self, name, owner="1"):
        try:
            self.bucket.blob("markers/" + name).upload_from_string(
                owner, if_generation_match=0, timeout=10
            )
            return True
        except PreconditionFailed:
            return False

    def claimed_by(self, slot, mid):
        return (
            self.bucket.blob("markers/rate-" + slot).download_as_text(timeout=10) == mid
        )

    def seen(self, mid):
        return self.bucket.blob("markers/sent-" + mid).exists(timeout=10)

    def store(self, job_id, video):
        blob = self.bucket.blob("media/" + job_id + ".mp4")
        try:
            blob.upload_from_filename(
                str(video), content_type="video/mp4", if_generation_match=0, timeout=90
            )
        except PreconditionFailed:
            pass
        expiry = int(time.time()) + 3600
        path = f"/v/{job_id}/{expiry}"
        token = signature(self.key, path.encode())[7:]
        return os.environ["BOT_URL"].rstrip("/") + path + "/" + token + ".mp4"

    def signed_download(self, job_id, expiry):
        blob = self.bucket.blob("media/" + job_id + ".mp4")
        if not self.credentials.valid:
            self.credentials.refresh(Request())
        return blob.generate_signed_url(
            version="v4",
            expiration=datetime.fromtimestamp(expiry, UTC),
            method="GET",
            service_account_email=os.environ["BOT_SERVICE_ACCOUNT"],
            access_token=self.credentials.token,
            response_disposition='attachment; filename="sheelgrab.mp4"',
        )

    def delete(self, mid):
        try:
            self.bucket.blob("media/" + mid + ".mp4").delete(timeout=20)
        except NotFound:
            pass
