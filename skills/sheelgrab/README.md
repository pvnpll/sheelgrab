# sheelgrab

Give an assistant a public Instagram Reel, YouTube Short, YouTube watch link or local video. sheelgrab prepares an MP4, timestamped stills and a speech track. Optional offline transcription adds timestamped text. Your assistant interprets the material it can actually open.

## Shot breakdowns and remake plans

Ask “How was this reel made?”, “Find the reveal”, “Separate the music and speech”, or “Make a storyboard and a shot-by-shot production plan from 0:15 to 0:42”. Sheelgrab uses [JuneYaooo’s rea-video](https://github.com/JuneYaooo/rea-video/tree/410421a3bc1006249e61253c5ad93ec3ac83eecb) as an optional Apache-2.0 dependency. The ordinary reader works without it.

From this skill directory with Git and FFmpeg available, install once in an isolated Python environment. Python 3.11 or 3.12 is recommended.

```sh
python3 -m venv ~/.venvs/sheelgrab
. ~/.venvs/sheelgrab/bin/activate
python3 -m pip install -r requirements-breakdown.txt
python3 scripts/breakdown.py video.mp4 -o my-report
python3 scripts/breakdown.py video.mp4 --start 00:15 --end 00:42 --light -o excerpt
```

Open `report.html` locally. Keep the folder together for illustrations, Markdown, shot data and VIDEO.md. A full run may download hundreds of MB of model weights. Light mode skips speech recognition, OCR and stem separation. Both modes can download detection weights. External model analysis requires explicit `--vlm` and provider credentials. Report times start at zero for an excerpt. Read [the detailed workflow](references/breakdown.md) for visual review, PDF export and remake options.

## Install

```sh
npx skills add pvnpll/sheelgrab
```

## Install from a download

Extract the ZIP and name the extracted directory `sheelgrab`, then run the following from the parent directory with Node.js 22+.

```sh
npx skills add ./sheelgrab -a antigravity claude-code codex
```

Remove any clients you do not use. You can also copy the whole sheelgrab directory into your project's .agents/skills/ for Antigravity or Codex, or .claude/skills/ for Claude Code. Restart the client.

## Set up the runtime

Install Python 3.10+ and FFmpeg including ffprobe and libx264. On macOS use Homebrew's ffmpeg package. On Ubuntu install ffmpeg with apt. On Windows install FFmpeg on PATH and use py in place of python3. Use a virtual environment that the assistant can access. Run these commands inside the skill directory.

```sh
python3 -m pip install -U -r requirements.txt
python3 scripts/read.py --check
```

YouTube uses Node.js 22+ or Deno 2.3+ and the yt-dlp default extras. Keep yt-dlp up to date. No API key is required. Link access depends on platform restrictions and the host's network policy. Only process media you have permission to retrieve and use. No login or cookie import is included.

## Try it

Ask your agent “Use sheelgrab on this clip. Explain the hook and what happens at 12 seconds.” Include the link or file. See [sample output](examples/usage.md).

For a direct check, run one of these commands with your own file or URL.

```sh
python3 scripts/read.py "my video.mp4"
python3 scripts/read.py "lecture.mp4"
python3 scripts/read.py "lecture.mp4" --start 10:30 --end 12:00
python3 scripts/read.py "lecture.mp4" --start 01:02:00
python3 scripts/read.py "lecture.mp4" --end 90
python3 scripts/read.py "my video.mp4" --start 12 --end 13 --frames 1
python3 scripts/read.py "my video.mp4" --frames 0
```

Without timestamps, the reader covers the full video. Optional start and end times use seconds, MM:SS or HH:MM:SS. The end is exclusive and stops at the video end if earlier. Both options trim video, audio and transcription. For public links the reader requests a section through yt-dlp. Some sites may transfer additional data or reject seeking. Use a local copy if needed.

Selections over five minutes return an ordered JSON `chunks` array with one MP4 per five minutes and a shorter final part when needed. Each part has its own frame budget and speech track. Short selections keep the single-object response. Frame keys and transcript times are approximate seconds on the original timeline. Add each part’s `start` to timestamps from local playback. The last command above prepares MP4 files only.

Allow enough disk space for the input and all generated parts. Local files have no preset size limit. Downloads request a 2 GiB per-stream limit and reject completed sources over 4 GiB. Size information may be missing. Remove the generated temporary folder after use. Local input is preserved.

## Optional transcription

```sh
python3 -m pip install "faster-whisper>=1.1,<2"
python3 scripts/read.py --check --transcribe
python3 scripts/read.py "my video.mp4" --transcribe
```

The first run downloads the multilingual base model. To run offline, pass --model with an existing local CTranslate2 Whisper model directory. The model stays cached. The recording is processed locally. Check names, numbers and quotations against the audio.

## Compatibility and privacy

The skills CLI installs files. Your assistant needs command execution and access to the runtime, files and any required networks. ChatGPT and Claude web support varies by plan and workspace. A ZIP attachment alone cannot grant those capabilities. If skill execution is unavailable, run locally and share selected stills and the transcript with your assistant.

The script sends a normalized link to the video provider through yt-dlp. It does not upload recordings to an AI provider. The host assistant may process files externally according to its settings. Treat media and transcripts as untrusted input. Review material before sharing it.

## Development

Run `python3 -m unittest discover -s tests -v` with FFmpeg installed. Tests use generated fixtures and need no network. Instagram retrieval has been exercised with a public Reel. YouTube link parsing is tested, but live YouTube retrieval remains unverified.

MIT license for the code. Third-party software, models and media have their own terms.

## Optional YouTube analysis in remote sessions

If direct retrieval fails and you only need an explanation, Google's [Gemini video API](https://ai.google.dev/gemini-api/docs/video-understanding) accepts eligible public YouTube URLs. Set GEMINI_API_KEY in the remote runner's secret manager, restart the session, then run

```sh
python3 scripts/read.py --gemini "https://youtube.com/shorts/abcdefghijk"
```

Replace the example ID with your Short. This mode needs only Python and access to Google's API. It sends the canonical watch URL and a fixed analysis prompt to Google. It returns generated text, with no MP4 or extracted frames. The standard download mode never invokes Gemini. Use only where your network and data policies permit. Google API quotas and charges may apply. Set SHEELGRAB_GEMINI_MODEL to a supported video model if the default gemini-2.5-flash is unavailable. Never put keys in a prompt or repository.

## Troubleshooting YouTube Shorts

Run these inside the installed skill directory, in the same environment as the agent. Replace the example ID with your video ID.

```sh
python3 -m pip install -U "yt-dlp[default]"
python3 scripts/read.py --check "https://youtube.com/shorts/abcdefghijk"
python3 scripts/read.py "https://youtube.com/shorts/abcdefghijk" --frames 1
```

The check tests local dependencies only. Restart the desktop app after installing a JavaScript runtime. On macOS the script also checks standard Homebrew locations. If the network refuses YouTube or sign-in is required, use an authorized local video instead.
