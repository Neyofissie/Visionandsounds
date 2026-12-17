"""Upload rendered clips to YouTube (Shorts) with the YouTube Data API v3.

One-time setup:
  1. In Google Cloud Console create a project, enable "YouTube Data API v3".
  2. Create an OAuth client ID and download it as client_secret.json:
     - command line: type "Desktop app"; the first upload opens a browser to sign in.
     - hosted web app: type "Web application", with <app URL>/oauth/youtube/callback as an
       authorized redirect URI; sign in from Settings.
  The sign-in is saved to token.json.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.force-ssl"]


def _service(client_secret: Path, token: Path, interactive: bool = True):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(token), SCOPES) if token.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        elif interactive:
            from google_auth_oauthlib.flow import InstalledAppFlow
            flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPES)
            creds = flow.run_local_server(port=0)
        else:
            raise RuntimeError("YouTube isn't connected. Open Settings and tap Connect YouTube.")
        token.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds)


# ---- browser sign-in (for the hosted web app) ----------------------------------
# Needs an OAuth client of type "Web application" whose authorized redirect URI is
# <your app URL>/oauth/youtube/callback.

def web_auth_start(client_secret: Path, redirect_uri: str) -> tuple[str, str, str | None]:
    """Return (google_sign_in_url, state, code_verifier)."""
    from google_auth_oauthlib.flow import Flow
    flow = Flow.from_client_secrets_file(str(client_secret), SCOPES, redirect_uri=redirect_uri)
    url, state = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="true")
    return url, state, getattr(flow, "code_verifier", None)


def web_auth_finish(client_secret: Path, redirect_uri: str, state: str, code_verifier: str | None,
                    callback_url: str, token: Path) -> None:
    from google_auth_oauthlib.flow import Flow
    flow = Flow.from_client_secrets_file(str(client_secret), SCOPES, redirect_uri=redirect_uri, state=state)
    if code_verifier:
        flow.code_verifier = code_verifier
    flow.fetch_token(authorization_response=callback_url)
    token.write_text(flow.credentials.to_json())


def channel_name(client_secret: Path, token: Path) -> str | None:
    try:
        yt = _service(client_secret, token, interactive=False)
        items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
        return items[0]["snippet"]["title"] if items else None
    except Exception:
        return None


def upload_folder(folder: Path, client_secret: Path, token: Path, privacy: str = "private",
                  schedule_start: str | None = None, interval_hours: float = 24.0,
                  category: str = "22", captions: bool = True, dry_run: bool = False,
                  only: set[str] | None = None, log=print, interactive: bool = True) -> None:
    from googleapiclient.http import MediaFileUpload

    manifest = json.loads((folder / "clips.json").read_text())
    when = datetime.fromisoformat(schedule_start).astimezone(timezone.utc) if schedule_start else None
    yt = None if dry_run else _service(client_secret, token, interactive)

    for clip in manifest["clips"]:
        if only is not None and clip["file"] not in only:
            continue
        if clip.get("youtube_id"):
            log(f"  skip {clip['file']} (already uploaded: {clip['youtube_id']})")
            continue
        tags = clip.get("hashtags", [])
        hashtags = " ".join(f"#{t}" for t in tags)
        title = clip["title"][:100 - 8].rstrip()
        if "#shorts" not in title.lower():
            title = f"{title} #shorts"
        body = {
            "snippet": {
                "title": title,
                "description": f"{clip.get('description', '')}\n\n{hashtags}".strip()[:4900],
                "tags": tags[:15],
                "categoryId": category,
            },
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
        }
        if when:
            body["status"]["privacyStatus"] = "private"  # required for scheduled publishing
            body["status"]["publishAt"] = when.strftime("%Y-%m-%dT%H:%M:%SZ")
            when += timedelta(hours=interval_hours)

        path = folder / clip["file"]
        log(f"  upload {path.name}: {title!r} ({body['status'].get('publishAt', privacy)})")
        if dry_run:
            continue
        req = yt.videos().insert(part="snippet,status", body=body,
                                 media_body=MediaFileUpload(str(path), chunksize=-1, resumable=True))
        resp = None
        while resp is None:
            status, resp = req.next_chunk()
            if status:
                log(f"    {int(status.progress() * 100)}%")
        clip["youtube_id"] = resp["id"]
        clip["youtube_publish_at"] = body["status"].get("publishAt")
        log(f"    done: https://youtube.com/shorts/{resp['id']}")

        srt = path.with_suffix(".srt")
        if captions and srt.exists():
            try:
                yt.captions().insert(
                    part="snippet",
                    body={"snippet": {"videoId": resp["id"], "language": manifest.get("language", "en"),
                                      "name": "Captions", "isDraft": False}},
                    media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream"),
                ).execute()
                log("    captions (CC) uploaded")
            except Exception as e:  # captions are a bonus; don't fail the run
                log(f"    captions upload skipped: {e}")
        (folder / "clips.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
