"""Cloud Shell maintenance for a retired sheelgrab Instagram account. Preview by default."""

import argparse
import hashlib
import json
import re
import subprocess

from google.cloud import storage
from google.oauth2.credentials import Credentials


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def gcloud(project, *args):
    return subprocess.check_output(["gcloud", *args, "--project", project], text=True)


def service(project, region, old, bucket):
    raw = gcloud(
        project,
        "run",
        "services",
        "describe",
        "sheelgrab-instabot",
        "--region",
        region,
        "--format=json",
    )
    svc = json.loads(raw)
    env = {
        e["name"]: e.get("value", "")
        for e in svc["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    current = env.get("IG_ACCOUNT_ID", "")
    check(
        current.isdigit() and current != old,
        "Stopped: missing or still-active account ID.",
    )
    check(env.get("BOT_BUCKET") == bucket, "Stopped: unexpected bucket.")
    status = svc["status"]
    rev = status["latestReadyRevisionName"]
    check(
        rev == status["latestCreatedRevisionName"]
        and any(
            t.get("revisionName") == rev and t.get("percent") == 100
            for t in status["traffic"]
        ),
        "Stopped: deploy the new account to 100% of traffic first.",
    )
    return current, rev, raw


def inventory(bucket, old):
    prefix = f"auth/{old}/"
    auth = list(bucket.list_blobs(prefix=prefix))
    owners = set()
    for blob in auth:
        kind = blob.name[len(prefix) :].split("/")[0]
        if kind in ("access", "grant", "pair"):
            data = json.loads(
                blob.download_as_text(if_generation_match=blob.generation)
            )
            owner = data.get("subject" if kind != "pair" else "user", "")
            if re.fullmatch("[0-9a-f]{64}", owner):
                owners.add(owner)
        elif kind == "enabled":
            owners.add(blob.name.rsplit("/", 1)[1])
    videos = []
    for blob in bucket.list_blobs(prefix="inbox/"):
        match = re.fullmatch(
            r"inbox/([a-f0-9]{64})/[0-9]{10}-([a-f0-9]{64})[.]mp4", blob.name
        )
        if not match:
            continue
        user, mid = match.groups()
        if user in owners or hashlib.sha256(user.encode()).hexdigest() in owners:
            videos.append(blob)
            original = bucket.get_blob(f"media/{mid}.mp4")
            if original:
                videos.append(original)
    return auth, videos


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("old")
    parser.add_argument("--region", default="us-central1")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    project, old = args.project, args.old
    check(
        re.fullmatch("[0-9]{5,30}", old), "Expected the retired numeric Instagram ID."
    )
    name = project + "-sheelgrab-media"
    current, revision, raw = service(project, args.region, old, name)
    secret = "sheelgrab-IG-TOKEN-" + old
    token = gcloud(project, "auth", "print-access-token").strip()
    bucket = storage.Client(project=project, credentials=Credentials(token)).get_bucket(
        name
    )
    check(
        (bucket.labels or {}).get("application") == "sheelgrab-instabot",
        "Stopped: bucket label mismatch.",
    )
    auth, videos = inventory(bucket, old)
    names = gcloud(project, "secrets", "list", "--format=value(name)").splitlines()
    exists = any(n.split("/")[-1] == secret for n in names)
    check(
        not exists or secret not in raw,
        "Stopped: the old secret is still referenced by the bot.",
    )
    print(f"Keeping active account {current}. Retiring {old}.")
    print(
        f"Old auth records: {len(auth)}, linked media files: {len(videos)}, dedicated old secret: {exists}"
    )
    if not args.apply:
        print("Preview only. Use --apply to delete the listed records.")
        return
    check(
        service(project, args.region, old, name)[:2] == (current, revision),
        "Service changed. Stopped.",
    )
    for blob in videos + auth:
        blob.delete(if_generation_match=blob.generation)
    if exists:
        gcloud(project, "secrets", "delete", secret, "--quiet")
    check(
        not list(bucket.list_blobs(prefix=f"auth/{old}/", max_results=1)),
        "Old auth records remain.",
    )
    check(not any(b.exists() for b in videos), "Linked files remain.")
    print(
        "Removed identified records. Shared credentials and unlinked files were left intact."
    )


if __name__ == "__main__":
    main()
