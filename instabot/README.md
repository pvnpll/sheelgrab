# sheelgrab-instabot

Send a public Instagram Reel or its direct URL by DM. The bot replies with a one-hour MP4 download link. Anyone with the link can read it until expiry. The bot responds to all eligible senders, without an allowlist. It does not analyze videos, post to a feed or require a laptop to stay on.

## Unified Login (System User)

From the repository root run `bash instabot/setup.sh PROJECT HANDLE REGION INSTAGRAM_ACCOUNT_ID`. Use the numeric Instagram account ID from Meta's Generate access tokens section. Enter the token only at the hidden prompt. This selects Facebook Graph for identity, subscriptions and replies. Verify the handle before typing deploy. For standalone commands export IG_LOGIN=unified and IG_ACCOUNT_ID first. Check the billing and bucket notes below. Live messaging requires testing separately.

## Deploy with Instagram Login

1. In Meta's app dashboard configure Instagram API with Instagram Login for the professional account. Enable messaging access in Instagram's connected tools settings. Obtain the Instagram user ID for this integration and a long-lived Instagram user access token with `instagram_business_basic` and `instagram_business_manage_messages`. Use the app secret for webhook signing. Choose a separate random webhook verify token and keep it for Meta's callback screen. Never send credentials in chat, commit them or pass them as command-line options.
2. Open Google Cloud Shell with a billing-enabled project. Upload and extract this project or clone it from GitHub. Use an account with permissions to enable APIs, deploy from source, create service accounts, manage the dedicated resources and grant their IAM roles. Review deploy.sh first. The script reserves a dedicated bucket named PROJECT_ID-sheelgrab-media and applies a one-day deletion policy to **everything in that bucket**. Confirm this name is unused or already dedicated exclusively to this bot. Do not point it at existing studio media.
3. From this folder run the following after replacing the placeholders. Use the version supported by your Meta app.

```bash
export PROJECT_ID=your-project-id
export IG_ACCOUNT_ID=your-numeric-instagram-id
export GRAPH_VERSION=vXX.X
bash deploy.sh
```

The script prompts privately for three values on first run and generates the task signing key. It uses Secret Manager, a private bucket, the sheelgrab queue and a separate Cloud Run service in us-central1 by default. Set REGION before running to select another supported location. The public service checks signatures on every incoming message and task. Google Cloud billing may apply even with scale-to-zero. Configure budgets and monitor queue depth before enabling public traffic.

4. In Meta configure the printed HTTPS /webhook URL and your chosen verify token. Subscribe the Instagram webhook to **messages** and subscribe the professional account to your app through the dashboard or the Instagram subscribed_apps API. Test with an app-role sender first. For unrelated users, meet Meta's current App Review, Advanced Access, privacy policy, data deletion, verification and Live mode requirements. A public Cloud Run URL alone does not grant public DM permissions.
5. Send a direct Reel link and then share the same Reel natively, at least 30 seconds apart. Check both downloads and audio on your phone. If Instagram provides only a thumbnail or an unsupported attachment, send a direct link instead. Do not share signed links in support tickets.

## Runtime and limits

- POST /webhook verifies the exact Meta body and checks recipient, sender and message age. It queues work before acknowledging. Only messaging events for the configured account are used. The queue holds the sender ID, timestamp, message hash and selected source URL, which may contain expiring media parameters. Keep access to Cloud Tasks restricted.
- POST /task validates its own signed payload. Named tasks deduplicate message IDs. One message per sender per 30-second time bucket is processed. Messages outside a 23-hour safety window are ignored. Only inbound DMs receive replies. A send marker is written before contacting Instagram. An ambiguous send is logged and never retried automatically to avoid duplicate replies. Check Cloud Run logs for unconfirmed replies, and ask the user to resend after resolving token or permissions issues.
- Media processing uses FFmpeg and the vendored sheelgrab v1.1.0 reader (pvnpll/sheelgrab, b5032e9, MIT). No Instagram login cookies or Gemini key are used. Direct links can fail due to platform or network restrictions. Only process authorized videos. Maximum duration is five minutes and output is limited to 100 MiB. Native shares need a supported permalink or accessible Meta video attachment. Temporary working files are removed at job completion.
- A signed /v link redirects to a private Cloud Storage GET URL with the same expiry. Cleanup runs after about 61 minutes. The bucket lifecycle is a delayed fallback for files and deduplication markers. Restrict access to cloud logs because request URLs can contain signed links or webhook verification parameters. A rotated task key invalidates outstanding links and pending tasks. Renew the Instagram token before expiry by adding a new secret version and redeploying. Pause the queue to stop processing.
- Monitor spending, abuse and rights complaints. Enforce a project-appropriate budget and publish a privacy and takedown contact before general availability.

## Test without sending messages

Use Python 3.12, FFmpeg and ffprobe.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m unittest -v
```

Set PUBLIC_REEL_TEST to a permitted public Reel URL to include an actual download. Tests simulate Meta sends, Cloud Tasks and storage. They require no account credentials.

### Verify account and subscription

In the same Cloud Shell session after deploy, run `python3 subscribe.py` to check the configured account against Instagram Login using the token in Secret Manager. The operator needs access to that secret. After setting the callback and checking the printed handle, run `python3 subscribe.py --subscribe` to request the messages field on an account with no visible subscriptions. If subscriptions already exist, use Meta's dashboard to add the field without replacing them. This helper never sends a DM.

## Switching professional accounts within one Meta app

One deployment answers one account at a time. Each account has its own Secret Manager entry named `sheelgrab-IG-TOKEN-<numeric ID>`. The deployment checks the token identity before changing the running service. The deploying operator needs access to that secret.

1. Authorize the new professional account in the same Meta app. Obtain its Instagram Login user ID and messaging token. Stop new message delivery from the old account, then allow in-flight work to finish.
2. From the repository's instabot directory in Cloud Shell, keep PROJECT_ID, GRAPH_VERSION and REGION unchanged. Export the new IG_ACCOUNT_ID and run `bash deploy.sh`. Supply the new token at the hidden prompt. For a previously used ID, update its secret version in Secret Manager first if necessary.
3. Confirm the printed handle. Keep the same webhook URL and verify token. Enable messages on the new account using Meta's dashboard or the subscription helper, then test with a DM. Revoke the old token and remove obsolete secret access once you no longer need rollback.

The new revision ignores old-account tasks. In-flight jobs on the old revision can finish. Existing download links keep their original expiry and scheduled cleanup as long as the task key, service and bucket stay unchanged. Switching Meta apps also requires replacing the app secret and setting up the new webhook and permissions.

## Guided first deployment from Cloud Shell

From the repository root run `bash instabot/setup.sh PROJECT_ID HANDLE us-central1` with the actual project ID and handle (without @). The project must already have billing enabled. Enter the Graph API version and Instagram Login token at the prompts. The helper checks the token against the requested username and resolves the professional account ID. Type `deploy` only after checking the target. For the first deployment supply the Meta app secret and your own random webhook verify token in the hidden prompts. Save that verify token privately for Meta. Existing secrets are reused. If an existing Instagram token has expired, add a new version in Secret Manager before redeploying.

In the Meta app, configure the callback for Instagram Login. Avoid replacing an unrelated active callback. Save the same verify token and enable messages. Return to the prompt and type `subscribe` to request the account subscription. Existing subscriptions require a manual check. Confirm with an app-role test DM before opening access to the public.

The default shared quota is 30 distinct retrieval jobs per India calendar day, including failed retrievals. The worker uses a Cloud Storage generation check to coordinate concurrent jobs. This does not cap all charges. Incoming requests, repeated file downloads, secret versions and container images can still generate usage. Check billing alerts and artifact retention before launch.
