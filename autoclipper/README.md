# AutoClipper

Automatic clipping, editing and captioning for YouTube Shorts automation.
Give it a long video (file or URL) and it gives you back ready-to-post vertical clips:

1. **Download**: any URL yt-dlp supports (YouTube, Twitch VODs, podcasts...) or a local file.
2. **Transcribe**: Whisper (`faster-whisper`) with word-level timestamps. Runs locally, no API needed.
3. **Find viral moments**: two modes:
   - **Built-in scoring** (free, offline): rates every possible 20–59 s window that starts and ends on a
     sentence by hook strength (questions, "you", numbers, power words), loudness and peaks
     (laughs, shouting), talking pace, and whether it ends on a complete thought.
   - **Claude AI** (`--ai`, or automatic when `ANTHROPIC_API_KEY` is set): reads the transcript like a
     Shorts editor, picks stand-alone moments with a strong hook and payoff, and writes the title,
     description and hashtags.
4. **Edit** each clip in one ffmpeg pass:
   - **Jump cuts**: removes dead air between words (`--max-gap`).
   - **Auto-reframe 16:9 → 9:16**: follows the speaker's face with a smooth "camera operator"
     motion. When no face is found it uses a blurred-background layout instead.
   - **Animated captions**: big bold 1–3-word captions, with the spoken word highlighted and popping.
   - **Hook title banner** for the first 3 seconds.
   - **Loudness** normalised to −14 LUFS (YouTube's target), 1080×1920 30 fps H.264.
5. **Export** for each clip: `.mp4`, `.srt` (closed captions), `.jpg` thumbnail, plus `clips.json` with
   the titles, descriptions, hashtags, scores and the reasons each clip was picked.
6. **Upload** (optional): posts to YouTube as Shorts, can schedule them N hours apart, and adds the
   SRT as a closed-caption (CC) track.

## Install

Requires Python 3.10+ and [ffmpeg](https://ffmpeg.org/download.html) on your PATH.

```bash
cd autoclipper
pip install -r requirements.txt
```

The first run downloads the Whisper model (~500 MB for `small`) and a 230 KB face-detection model.

## Web app

```bash
python -m autoclipper web          # then open http://127.0.0.1:8000
```

- **New project**: paste a link or drag in a file, choose the number and length of clips, turn
  Claude on or off, and pick the framing, caption colour, ALL CAPS, title banner and jump cuts. A
  live phone preview shows the style.
- **Progress**: each project shows its steps (get video, transcribe, find moments, edit clips), a
  progress bar and a log. Work runs in the background, one task at a time, so you can start several
  projects and leave them queued.
- **Review**: watch each clip in the browser, edit its title, description and hashtags, re-render
  it (for a new title banner, framing or caption colour), download the MP4 or captions, or delete it.
- **Upload**: pick clips and upload them to YouTube right away or on a schedule
  (e.g. one every 24 hours). Uploaded clips link to their Short.
- **Settings**: add a Claude API key (kept in memory only) and your Google `client_secret.json`.

Projects are stored in `./projects/` (change with `--data`) and are still there after a restart.
The server only listens on your own computer by default. To reach it from other devices, set
`APP_PASSWORD` and start it with `--host 0.0.0.0`; it refuses to listen publicly without a password.

## Deploy online (use it from your phone)

The repo includes a `Dockerfile` and a Render blueprint (`render.yaml`), so it runs on any host
that can run a Docker container with about 2 GB of RAM and a disk.

### Render (can be done entirely from a phone)

1. Sign in at [dashboard.render.com](https://dashboard.render.com) with GitHub.
2. **New → Blueprint**, pick this repository and the branch to deploy.
3. Fill in **APP_PASSWORD** (the password you'll type to open the app). **ANTHROPIC_API_KEY** is
   optional and turns on Claude clip picking. **SECRET_KEY** is generated for you.
4. Tap **Apply**. The first build takes about 10 minutes. You then get an address like
   `https://autoclipper-xxxx.onrender.com`.
5. Open it on your phone, sign in, and use **Share → Add to Home Screen** to get an app icon.

The blueprint asks for Render's *Standard* plan (2 GB RAM) plus a 10 GB disk for your projects;
both are paid (see [render.com/pricing](https://render.com/pricing)). Smaller plans run out of
memory during transcription. You can change the plan on the Blueprint screen before applying.

### Other hosts

Railway, Fly.io, Google Cloud Run, a VPS and so on all work with the Dockerfile. Set:

| Variable | Needed | What it is |
|---|---|---|
| `APP_PASSWORD` | yes | login password; the app won't start on a public address without one |
| `SECRET_KEY` | recommended | any long random string, used to sign login cookies |
| `ANTHROPIC_API_KEY` | optional | turns on Claude clip picking and titles |
| `PUBLIC_URL` | if not on Render | the app's https address, used for the YouTube sign-in redirect |
| `PORT` | set by most hosts | port to listen on (default 8000) |
| `DATA_DIR` | optional | where projects are stored (default `/data`; mount a persistent disk there) |

### YouTube on a hosted app

- **Uploading:** in Google Cloud Console create the OAuth client as **Web application** and add
  `https://YOUR-APP-ADDRESS/oauth/youtube/callback` as an authorized redirect URI. Settings shows the
  exact address. Upload the JSON in Settings and tap **Connect YouTube**.
- **Downloading from links:** YouTube often blocks downloads from cloud servers ("confirm you're
  not a bot"). If that happens, upload the video file from your phone instead, or add a
  `cookies.txt` from a spare Google account in Settings.

## Command line

```bash
# Clip a YouTube video into 5 Shorts (built-in scoring)
python -m autoclipper run "https://www.youtube.com/watch?v=VIDEO_ID" -o output

# Let Claude pick the moments and write titles (sign in once with `ant auth login`, or set ANTHROPIC_API_KEY)
python -m autoclipper run podcast.mp4 --ai -n 8 --context "Personal finance podcast for people in their 20s"

# Different look: green highlight, keep natural pauses, blurred-background layout
python -m autoclipper run talk.mp4 --style green --no-jumpcuts --layout blur

# Clip, then upload and schedule one Short every 6 hours starting at a set time
python -m autoclipper run "https://youtu.be/VIDEO_ID" --ai --upload \
    --schedule 2027-01-05T17:00:00+00:00 --interval 6
```

Useful options (`python -m autoclipper run -h` for all):

| Option | Default | What it does |
|---|---|---|
| `-n / --count` | 5 | number of clips |
| `--min-len / --max-len` | 20 / 59 | clip length in seconds (keep under 60 for Shorts) |
| `--whisper-model` | small | `tiny`, `base`, `small`, `medium`, `large-v3` (bigger is more accurate but slower) |
| `--device` | auto | `cuda` for an NVIDIA GPU |
| `--layout` | auto | `crop` (face-tracked), `blur` (whole frame on blurred bg), `fit`, `auto` |
| `--style` | bold | caption colours: `bold` (yellow), `green`, `red`, `minimal` |
| `--font / --fonts-dir` | DejaVu Sans | e.g. `--font Montserrat --fonts-dir ./fonts` |
| `--max-gap` | 0.45 | silences longer than this get cut |
| `--no-hook`, `--no-uppercase`, `--no-jumpcuts` | | turn features off |
| `--tags` | | extra hashtags added to every clip, e.g. `--tags finance,money` |
| `--transcript` | | reuse a transcript JSON (`output/transcript.json` is cached automatically) |

Re-running on the same output folder reuses the cached transcript, so you can tweak the style quickly.
You can also edit `clips.json` (titles, descriptions, hashtags) before uploading.

## YouTube upload setup

1. Go to [Google Cloud Console](https://console.cloud.google.com/), create a project and enable
   **YouTube Data API v3**.
2. Under *APIs & Services → OAuth consent screen*, set it up and add your Google account as a test user.
3. Under *Credentials*, create an **OAuth client ID** of type **Desktop app** and download it as
   `client_secret.json` into the folder you run the command from.
4. Upload:

   ```bash
   python -m autoclipper upload output --privacy private            # check them first
   python -m autoclipper upload output --schedule 2027-01-05T17:00:00+00:00 --interval 24
   python -m autoclipper upload output --dry-run                    # preview only
   ```

   The first time, a browser window opens to sign in. The login is saved in `token.json`. Each
   uploaded clip's video ID is written back into `clips.json`, so re-running skips clips that are
   already uploaded.

Note: the default API quota allows about 6 uploads per day. Videos uploaded through an unverified
Google Cloud project are locked to private until the project passes Google's API audit.

## Automating a channel

Run it on a schedule (cron or Task Scheduler) against new videos, for example:

```bash
# every day at 09:00: clip the newest video of a channel you own or have rights to, and schedule the Shorts
0 9 * * * cd /path/to/autoclipper && python -m autoclipper run "$(yt-dlp --get-id --playlist-end 1 \
  'https://www.youtube.com/@YOUR_CHANNEL/videos' | sed 's|^|https://youtu.be/|')" \
  -o "output/$(date +\%F)" --ai --upload --schedule "$(date -d 'tomorrow 17:00' -Iseconds)" --interval 8
```

Only clip videos you own or have permission to reuse. YouTube treats unedited reuploads of other
people's content as "reused content", which can't be monetized and risks copyright strikes.

## How the pieces fit

```
autoclipper/
  cli.py         command line
  pipeline.py    the clipping pipeline (shared by the CLI and web app)
  web.py         web app server (FastAPI) + background worker
  auth.py        password login for the hosted app
  static/        the web app's page (index.html)
  download.py    yt-dlp / local files
  transcribe.py  faster-whisper -> words with timestamps (cached JSON)
  scoring.py     built-in viral-moment scoring
  ai.py          Claude clip picker + titles/descriptions/hashtags (structured output)
  edit.py        jump-cut ranges + timeline remapping
  reframe.py     YuNet face tracking + smooth camera path
  captions.py    animated ASS captions, SRT export
  render.py      single-pass ffmpeg render
  upload.py      YouTube Data API upload, scheduling, CC tracks
```
