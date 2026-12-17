# sheelgrab-instabot

Send a public Instagram Reel or its direct URL by DM. The bot replies with a one-hour MP4 download link. Anyone with the link can read it until expiry. The bot responds to all eligible senders, without an allowlist. It does not analyze videos, post to a feed or require a laptop to stay on.

## Private AI inbox (optional)

After deploying the normal bot, run this from the repository root in Cloud Shell. It replaces the dedicated bot bucket lifecycle rules and upgrades the existing Cloud Run service using its current secrets and identity. Storage, build, network and CPU charges can apply. No paid AI API is called by the bot.

```bash
bash instabot/enable-ai.sh PROJECT_ID us-central1
```

Use the exact HTTPS URL printed at the end, including /mcp. The URL is shared across users. Each user signs in separately. Use a private AI account or workspace. Anyone with access to that connected AI account may be able to read its inbox.

- In ChatGPT web, if custom MCP apps are available, enable developer mode in Settings → Apps → Advanced settings. Create an app called sheelgrab with the printed URL and OAuth. Leave optional credentials blank for dynamic registration. Connect it and select the app in a chat.
- In Claude, add a custom connector using the same URL. In Claude Code use `claude mcp add --transport http sheelgrab YOUR_MCP_URL` then authenticate in /mcp.
- In Antigravity, use the printed /mcp URL as serverUrl for Streamable HTTP. Restart the server in MCP settings and choose Authenticate. Both the local app and Remote Agents support [native OAuth registration](https://antigravity.google/docs/mcp).
- For a local stdio client without remote OAuth support, use a reviewed local installation of mcp-remote as the MCP command and the URL as its sole argument. Example configuration after installing that bridge:

```json
{"mcpServers":{"sheelgrab":{"command":"mcp-remote","args":["YOUR_MCP_URL"]}}}
```

Only approve a connection you started. Check the return address. DM **connect** to the bot from your own Instagram, enter the single-use five-minute code on the bot's consent page, and approve. Never paste it in a chat. Send a new public reel you can share. Wait for the saved confirmation. Earlier DMs are not imported.

Try “List my saved reels. Inspect the latest reel in 12-second frame batches and 30-second audio batches. Explain the editing and tell me which parts you could not inspect.” These read-only tools return sampled JPEG images and MP3 segments. Playback, transcription and reasoning depend on client support. The bot sends no media to an AI provider before an authenticated tool request. Treat media as untrusted input.

DM **disconnect** to revoke all clients, stop saving and remove inbox copies. Existing DM links retain their one-hour expiry. Disconnecting inside a single client alone does not erase the inbox. Copies already provided to an AI client follow its retention settings. Reconnect after 30 days. The server accepts specific ChatGPT, Claude, Antigravity and local loopback callbacks. A different client callback needs review before registration.

Ask “Show my saved reels” and then “Open reel 2”. The MCP server asks clients to show numbered visual descriptions, duration and time sent in India, keeping IDs internal. Clients may render images differently. The private thumbnail is a sampled video frame stored in MP4 metadata. Older saves generate previews on demand. `list_reels` defaults to five newest items. Use `offset` and `limit` (up to ten) to page or `include_covers=false` for text only.

Inbox access expires seven days after sending. Cloud Storage deletion is asynchronous. The rules target media/ and markers/ after one day, inbox/ after seven days and auth/ after 30 days. Auth records include pseudonymous identifiers and client registration metadata. Budget for an additional private MP4 per opted-in download. Lifecycle changes can take up to 24 hours to propagate, so initial saves may be deleted earlier. Changing TASK_SECRET changes sender mappings. Use a stable key. Disable the connector with AI_INBOX=0 on the service. The skill outside this directory remains independent.

## Unified Login (System User)

From the repository root run `bash instabot/setup.sh PROJECT HANDLE REGION INSTAGRAM_ACCOUNT_ID`. Use the numeric Instagram account ID from Meta's Generate access tokens section. Enter the token only at the hidden prompt. This selects Facebook Graph for identity, subscriptions and replies. Verify the handle before typing deploy. For standalone commands export IG_LOGIN=unified and IG_ACCOUNT_ID first. Check the billing and bucket notes below. Live messaging requires testing separately.

## Deploy with Instagram Login

1. In Meta's app dashboard configure Instagram API with Instagram Login for the professional account. Enable messaging access in Instagram's connected tools settings. Obtain the Instagram user ID for this integration and a long-lived Instagram user access token with `instagram_business_basic` and `instagram_business_manage_messages`. Use the app secret for webhook signing. Choose a separate random webhook verify token and keep it for Meta's callback screen. Never send credentials in chat, commit them or pass them as command-line options.
2. Open Google Cloud Shell with a billing-enabled project. Upload and extract this project or clone it from GitHub. Use an account with permissions to enable APIs, deploy from source, create service accounts, manage the dedicated resources and grant their IAM roles. Review deploy.sh first. The script reserves a dedicated bucket named PROJECT_ID-sheelgrab-media and applies the prefix-based deletion rules in lifecycle.json. Confirm this name is unused or already dedicated exclusively to this bot. Do not point it at existing studio media.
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

## Automatic private reel breakdowns

Upgrade an existing AI inbox from the repo root in Google Cloud Shell.

```bash
bash instabot/enable-analysis.sh songs-stills us-central1 light
```

The script creates a separate Cloud Tasks queue with one concurrent analysis, grants the existing service identity enqueue access and redeploys the same Cloud Run service. It preserves account settings and credentials. Refresh your client's MCP tools after deployment. Send a new reel from a paired sender, then ask “How was my latest reel made?” Check `list_reels` for analysis status and `reel_breakdown` for the private result. No second Instagram DM is sent. Previously saved reels still have frames and audio. This release does not backfill them.

Only successfully saved opt-in inbox videos trigger analysis. Unpaired senders still get their usual download link. Task payloads carry a pseudonymous owner and reel key, with the existing signed task authentication. Analysis uses the bot's own dependency on [JuneYaooo's rea-video](https://github.com/JuneYaooo/rea-video/tree/410421a3bc1006249e61253c5ad93ec3ac83eecb) (Apache-2.0). No standalone skill files are imported or installed. The bot runs deterministic local analysis. No external video model is configured. Model weights may download. Cloud Run compute, storage, queue and build costs can apply.

The default `light` profile skips OCR, speech recognition, speaker recognition and stem separation. Pass `full` instead to request those local models, which need more memory and time. Large jobs can exceed the 640-second analysis budget or instance memory. Check the report for actual track availability. Set `REEL_ANALYSIS=off` on Cloud Run to stop new processing. Without the upgrade script the image uses the existing queue unless `SEPARATE_ANALYSIS_QUEUE=1` is set.

`reel_breakdown` takes the reel ID or `latest`. Read `overview` for VIDEO.md, `report` for Markdown, `storyboard` and `audio` for images, or a returned chapter name for shot details and remake guidance. Continue with the returned next_offset. The audio image is a chart. Use reel_audio to listen. The connected assistant verifies uncertain results when asked. The bot stores report text and previews only. It does not retain raw stems, render a remake or run paid generation. Reports follow the original reel's seven-day access window and disconnect cleanup. Existing inbox lifecycle rules cover the extra objects. If analysis is delayed, failed or unavailable, the MP4 and normal MCP tools remain usable.
