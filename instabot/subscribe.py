"""Check Instagram Login identity and subscribe this app to DMs from Cloud Shell."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--subscribe",
        action="store_true",
        help="Enable messages for this app after verifying identity",
    )
    parser.add_argument("--verify-only", action="store_true", help="Check account identity without reading subscriptions")
    parser.add_argument("--identify", action="store_true", help="Verify IG_HANDLE with a token from stdin")
    args = parser.parse_args()
    version = os.environ["GRAPH_VERSION"]
    unified = os.getenv("IG_LOGIN") == "unified"
    host = "graph.facebook.com" if unified else "graph.instagram.com"
    account = os.getenv("IG_ACCOUNT_ID", "")
    if unified and not account.isdigit():
        sys.exit("Unified Login requires a numeric Instagram account ID.")
    if (not args.identify and not account.isdigit()) or not re.fullmatch(r"v\d+\.\d+", version):
        sys.exit("Check IG_ACCOUNT_ID and GRAPH_VERSION")
    secret = sys.stdin.read().strip() if args.identify else subprocess.check_output(
        [
            "gcloud",
            "secrets",
            "versions",
            "access",
            "latest",
            f"--secret=sheelgrab-IG-TOKEN-{account}",
            "--project=" + os.environ["PROJECT_ID"],
        ],
        text=True,
    ).strip()

    def graph(path, params=None):
        request = urllib.request.Request(
            f"https://{host}/" + version + "/" + path,
            headers={"Authorization": "Bearer " + secret},
            data=urllib.parse.urlencode(params).encode() if params else None,
        )
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                sys.exit(
                    f"Instagram HTTP {error.code}. Check token, app version and messaging permissions."
                )
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                code = getattr(getattr(error, "reason", error), "errno", None)
                if params or attempt == 3:
                    sys.exit(f"Meta connection failed (errno {code}). Check the account subscription in the Meta dashboard.")
                print("Meta connection failed. Retrying read...", file=sys.stderr)
                time.sleep(2 ** attempt)


    profile = graph(account + "?fields=id,username" if unified else "me?fields=user_id,username")
    if unified:
        if str(profile.get("id")) != account:
            sys.exit("Unexpected Instagram account ID.")
        profile["user_id"] = account
    expected = os.environ.get("IG_HANDLE", "")
    if expected and profile.get("username", "").casefold() != expected.casefold():
        sys.exit("The Instagram token does not match the requested handle.")
    if args.identify:
        uid = str(profile.get("user_id", ""))
        if not expected or not uid.isdigit():
            sys.exit("Missing Instagram handle or professional account ID.")
        print(uid)
        return
    if str(profile.get("user_id")) != account:
        sys.exit("Token belongs to a different account. No changes made.")
    print("Verified @" + profile["username"])
    if args.verify_only:
        return
    path = account + "/subscribed_apps"
    if args.subscribe:
        existing = graph(path).get("data", [])
        # Preserve unrelated subscriptions. The list may contain other apps.
        if existing:
            print(
                "Existing subscriptions detected. Use the Meta dashboard to add messages without replacing other fields."
            )
        elif not graph(path, {"subscribed_fields": "messages"}).get("success"):
            sys.exit("Meta did not confirm the subscription.")
    print("Visible subscriptions:")
    for row in graph(path).get("data", []):
        print(row.get("name", row.get("id")), row.get("subscribed_fields", []))


if __name__ == "__main__":
    main()
