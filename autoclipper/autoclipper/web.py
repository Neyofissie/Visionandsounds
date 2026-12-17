"""AutoClipper web app: a local FastAPI server plus a single-page UI (static/index.html).

Start it with `python -m autoclipper web`, then open http://127.0.0.1:8000.
Projects live in ./projects/<id>/ (the same layout the CLI writes), so they survive restarts.
Heavy work (transcribing, rendering, uploading) runs one task at a time on a background worker.
"""
from __future__ import annotations

import json
import os
import queue
import re
import secrets
import shutil
import threading
import time
import traceback
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi import Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import auth, pipeline

STATIC = Path(__file__).parent / "static"
ID_RE = re.compile(r"^[a-z0-9-]{6,64}$")
ALLOWED_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mp3", ".m4a", ".wav"}


class LoginIn(BaseModel):
    password: str


class KeyIn(BaseModel):
    key: str

class ClipEdit(BaseModel):
    title: str | None = None
    description: str | None = None
    hashtags: list[str] | None = None

class RerenderIn(BaseModel):
    style: str | None = None
    layout: str | None = None
    uppercase: bool | None = None
    hook: bool | None = None
    jumpcuts: bool | None = None

class UploadIn(BaseModel):
    files: list[str]
    privacy: str = "private"
    schedule: str | None = None
    interval: float = 24.0


class Store:
    """Projects on disk + live status in memory."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.tasks: queue.Queue = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()
        # Anything that was mid-run when the server stopped can't resume.
        for d in self.root.iterdir():
            if not d.is_dir():
                continue
            st = self._read(d / "status.json")
            if st and st.get("state") in ("queued", "running"):
                st.update(state="error", message="Interrupted: the server stopped while this was running.")
                (d / "status.json").write_text(json.dumps(st, indent=2))

    # ---- paths / io -------------------------------------------------------
    def dir(self, pid: str) -> Path:
        if not ID_RE.match(pid):
            raise HTTPException(404, "Unknown project")
        d = self.root / pid
        if not d.is_dir():
            raise HTTPException(404, "Unknown project")
        return d

    @staticmethod
    def _read(p: Path) -> dict | None:
        try:
            return json.loads(p.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    def status(self, pid: str) -> dict:
        return self._read(self.dir(pid) / "status.json") or {}

    def set_status(self, pid: str, **kw) -> None:
        with self.lock:
            p = self.root / pid / "status.json"
            st = self._read(p) or {}
            if "log" in kw:
                st.setdefault("log", []).append({"t": time.time(), "msg": kw.pop("log")})
                st["log"] = st["log"][-200:]
            st.update(kw, updated=time.time())
            p.write_text(json.dumps(st, indent=2))

    # ---- background worker -------------------------------------------------
    def submit(self, pid: str, kind: str, fn) -> None:
        self.set_status(pid, state="queued", task=kind, message="Waiting for the worker", progress=0.0)
        self.tasks.put((pid, kind, fn))

    def _worker(self) -> None:
        while True:
            pid, kind, fn = self.tasks.get()
            if not (self.root / pid).is_dir():
                continue  # deleted while queued
            self.set_status(pid, state="running", task=kind, started=time.time())

            def progress(stage: str, frac: float, msg: str) -> None:
                self.set_status(pid, stage=stage, progress=round(frac, 4), message=msg, log=msg)

            try:
                fn(progress)
                self.set_status(pid, state="done", progress=1.0, stage="done", task=None)
            except BaseException as e:  # SystemExit from deep helpers too; keep the worker alive
                if isinstance(e, KeyboardInterrupt):
                    raise
                msg = str(e) or e.__class__.__name__
                traceback.print_exc()
                if (self.root / pid).is_dir():
                    self.set_status(pid, state="error", message=msg, log=f"Error: {msg}", task=None)


PUBLIC = {"/login", "/healthz", "/manifest.webmanifest", "/icon.svg"}

MANIFEST = {"name": "AutoClipper", "short_name": "AutoClipper", "start_url": "/", "display": "standalone",
            "background_color": "#0b0c0e", "theme_color": "#0b0c0e",
            "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}]}
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="112" '
        'fill="#ffd23f"/><path d="M200 150 L370 256 L200 362 Z" fill="#1a1500"/></svg>')


def create_app(data: Path, local: bool = True) -> FastAPI:
    store = Store(data)
    app = FastAPI(title="AutoClipper", docs_url=None, redoc_url=None, openapi_url=None)
    secret_file = store.root / "client_secret.json"
    token_file = store.root / "token.json"
    cookies_file = store.root / "cookies.txt"
    os.environ.setdefault("YTDLP_COOKIES", str(cookies_file))
    oauth_pending: dict[str, tuple[str | None, float]] = {}
    channel_cache: dict[str, str | None] = {}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path not in PUBLIC and not auth.valid(request.cookies.get(auth.COOKIE)):
            if path.startswith(("/api/", "/files/")):
                return JSONResponse({"detail": "Please sign in"}, status_code=401)
            return RedirectResponse("/login", status_code=303)
        # Changes must come from our own page: the custom header forces browsers to run a
        # CORS preflight, which this server never approves, so other websites can't post here.
        if request.method in ("POST", "PATCH", "PUT", "DELETE") and request.headers.get("x-autoclipper") != "1":
            return JSONResponse({"detail": "Missing X-AutoClipper header"}, status_code=403)
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp

    def public_url(request: Request) -> str:
        url = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or str(request.base_url)
        return url.rstrip("/")

    def redirect_uri(request: Request) -> str:
        return public_url(request) + "/oauth/youtube/callback"

    def client_type() -> str | None:
        try:
            d = json.loads(secret_file.read_text())
            return "web" if "web" in d else "installed" if "installed" in d else None
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    # ---- UI / login ------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse(MANIFEST, media_type="application/manifest+json")

    @app.get("/icon.svg")
    def icon():
        return HTMLResponse(ICON, media_type="image/svg+xml")

    @app.get("/login", response_class=HTMLResponse)
    def login_page():
        if not auth.enabled():
            return RedirectResponse("/", status_code=303)
        return auth.LOGIN_PAGE

    @app.post("/login")
    def login(body: LoginIn, request: Request):
        ip = request.client.host if request.client else "?"
        if auth.locked(ip):
            raise HTTPException(429, "Too many wrong passwords. Try again in 10 minutes.")
        if not auth.check(ip, body.password):
            raise HTTPException(401, "Wrong password.")
        resp = JSONResponse({"ok": True})
        resp.set_cookie(auth.COOKIE, auth.make_token(), max_age=auth.MAX_AGE, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
        return resp

    @app.post("/logout")
    def logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(auth.COOKIE)
        return resp

    # ---- settings ------------------------------------------------------------
    @app.get("/api/settings")
    def settings(request: Request):
        connected = token_file.exists()
        if connected and "name" not in channel_cache and secret_file.exists():
            from .upload import channel_name
            channel_cache["name"] = channel_name(secret_file, token_file)
        return {"ai_available": pipeline.ai_available(),
                "youtube_secret": secret_file.exists(), "youtube_connected": connected,
                "youtube_client_type": client_type(), "youtube_channel": channel_cache.get("name"),
                "redirect_uri": redirect_uri(request), "local": local, "auth": auth.enabled(),
                "cookies": cookies_file.exists(), "data_dir": str(store.root)}

    @app.post("/api/settings/anthropic-key")
    def set_key(body: KeyIn, request: Request):
        key = body.key.strip()
        if key:
            os.environ["ANTHROPIC_API_KEY"] = key  # this server process only; never written to disk
        else:
            os.environ.pop("ANTHROPIC_API_KEY", None)
        return settings(request)

    @app.post("/api/settings/youtube-secret")
    async def set_secret(request: Request, file: UploadFile = File(...)):
        raw = await file.read()
        try:
            data = json.loads(raw)
            assert "installed" in data or "web" in data
        except Exception:
            raise HTTPException(400, "That isn't a Google OAuth client file (client_secret.json).")
        if not local and "web" not in data:
            raise HTTPException(400, "On a hosted server, create the OAuth client as type \"Web application\" "
                                     f"with this redirect URI: {redirect_uri(request)}")
        secret_file.write_bytes(raw)
        token_file.unlink(missing_ok=True)
        channel_cache.clear()
        return settings(request)

    @app.delete("/api/settings/youtube-token")
    def disconnect_youtube(request: Request):
        token_file.unlink(missing_ok=True)
        channel_cache.clear()
        return settings(request)

    @app.post("/api/settings/cookies")
    async def set_cookies(request: Request, file: UploadFile = File(...)):
        raw = await file.read()
        if b"# Netscape HTTP Cookie File" not in raw[:200] and b"\t" not in raw:
            raise HTTPException(400, "That doesn't look like a cookies.txt file (Netscape format).")
        cookies_file.write_bytes(raw)
        return settings(request)

    @app.delete("/api/settings/cookies")
    def delete_cookies(request: Request):
        cookies_file.unlink(missing_ok=True)
        return settings(request)

    @app.get("/oauth/youtube/start")
    def oauth_start(request: Request):
        if client_type() != "web":
            raise HTTPException(400, "Upload a Web application client_secret.json in Settings first.")
        from .upload import web_auth_start
        if request.url.scheme == "http":
            os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"  # local testing over plain http
        url, state, verifier = web_auth_start(secret_file, redirect_uri(request))
        now = time.time()
        for k in [k for k, (_, t) in oauth_pending.items() if now - t > 900]:
            oauth_pending.pop(k)
        oauth_pending[state] = (verifier, now)
        return RedirectResponse(url, status_code=303)

    @app.get("/oauth/youtube/callback")
    def oauth_callback(request: Request, state: str = "", error: str = ""):
        if error:
            return RedirectResponse(f"/#/settings?yt=error&msg={error}", status_code=303)
        pending = oauth_pending.pop(state, None)
        if not pending:
            return RedirectResponse("/#/settings?yt=error&msg=expired", status_code=303)
        from .upload import web_auth_finish
        cb = redirect_uri(request) + "?" + request.url.query
        try:
            web_auth_finish(secret_file, redirect_uri(request), state, pending[0], cb, token_file)
        except Exception as e:
            traceback.print_exc()
            return RedirectResponse("/#/settings?yt=error&msg=" + re.sub(r"[^\w .-]", "", str(e))[:120],
                                    status_code=303)
        channel_cache.clear()
        return RedirectResponse("/#/settings?yt=ok", status_code=303)

    # ---- projects ------------------------------------------------------------
    def summary(d: Path) -> dict:
        st = store._read(d / "status.json") or {}
        man = store._read(d / "clips.json") or {}
        meta = store._read(d / "meta.json") or {}
        clips = man.get("clips", [])
        return {"id": d.name, "name": meta.get("name", d.name), "created": meta.get("created", 0),
                "state": st.get("state"), "progress": st.get("progress", 0), "message": st.get("message", ""),
                "task": st.get("task"), "clips": len(clips),
                "thumb": f"/files/{d.name}/{Path(clips[0]['file']).with_suffix('.jpg').name}" if clips else None}

    @app.get("/api/projects")
    def list_projects():
        items = [summary(d) for d in store.root.iterdir() if d.is_dir() and (d / "meta.json").exists()]
        return sorted(items, key=lambda x: x["created"], reverse=True)

    @app.post("/api/projects")
    async def create_project(options: str = Form("{}"), url: str = Form(""),
                             file: UploadFile | None = File(None)):
        try:
            raw = json.loads(options)
            for k in ("source", "transcript", "fonts_dir", "device"):  # never take paths from the browser
                raw.pop(k, None)
            opts = pipeline.JobOptions.from_dict(raw)
        except Exception:
            raise HTTPException(400, "Invalid options")
        url = url.strip()
        if not url and not file:
            raise HTTPException(400, "Add a video link or upload a file.")
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "The link must start with http:// or https://")

        pid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        d = store.root / pid
        d.mkdir()
        source_path = None
        if file and file.filename:
            ext = Path(file.filename).suffix.lower()
            if ext not in ALLOWED_EXT:
                shutil.rmtree(d)
                raise HTTPException(400, f"Unsupported file type {ext}")
            (d / "_source").mkdir()
            source_path = d / "_source" / f"upload{ext}"
            with source_path.open("wb") as f:
                while chunk := await file.read(1 << 20):
                    f.write(chunk)
            name = Path(file.filename).stem
            opts.source = file.filename
        else:
            opts.source = url
            name = url
        (d / "meta.json").write_text(json.dumps({"name": name[:120], "created": time.time()}))
        store.submit(pid, "clip", lambda progress: pipeline.run(opts, d, progress, source_path))
        return summary(d)

    @app.get("/api/projects/{pid}")
    def get_project(pid: str):
        d = store.dir(pid)
        job = store._read(d / "job.json") or {}
        return {**summary(d), "status": store.status(pid),
                "manifest": store._read(d / "clips.json"), "options": job.get("options")}

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str):
        d = store.dir(pid)
        if store.status(pid).get("state") == "running":
            raise HTTPException(409, "This project is still running. Wait for it to finish first.")
        shutil.rmtree(d)
        return {"ok": True}

    def manifest_of(d: Path) -> dict:
        man = store._read(d / "clips.json")
        if not man:
            raise HTTPException(404, "No clips yet")
        return man

    @app.patch("/api/projects/{pid}/clips/{idx}")
    def edit_clip(pid: str, idx: int, body: ClipEdit):
        d = store.dir(pid)
        with store.lock:
            man = manifest_of(d)
            if not 0 <= idx < len(man["clips"]):
                raise HTTPException(404, "Unknown clip")
            clip = man["clips"][idx]
            if body.title is not None:
                if body.title.strip() != clip["title"]:
                    clip["title_changed"] = True  # banner is burned in; re-render to update it
                clip["title"] = body.title.strip()[:100]
            if body.description is not None:
                clip["description"] = body.description[:4900]
            if body.hashtags is not None:
                clip["hashtags"] = [re.sub(r"[^\w-]", "", t.lstrip("#").lower()) for t in body.hashtags if t.strip()][:15]
            (d / "clips.json").write_text(json.dumps(man, indent=2, ensure_ascii=False))
        return clip

    @app.post("/api/projects/{pid}/clips/{idx}/rerender")
    def rerender_clip(pid: str, idx: int, body: RerenderIn | None = None):
        d = store.dir(pid)
        man = manifest_of(d)
        if not 0 <= idx < len(man["clips"]):
            raise HTTPException(404, "Unknown clip")
        if store.status(pid).get("state") in ("queued", "running"):
            raise HTTPException(409, "This project is busy. Try again when it has finished.")
        overrides = {k: v for k, v in (body.model_dump() if body else {}).items() if v is not None}

        def task(progress):
            clip = pipeline.rerender(d, idx, progress, overrides)
            with store.lock:
                m = store._read(d / "clips.json")
                m["clips"][idx].pop("title_changed", None)
                (d / "clips.json").write_text(json.dumps(m, indent=2, ensure_ascii=False))
            return clip

        store.submit(pid, "rerender", task)
        return {"ok": True}

    @app.delete("/api/projects/{pid}/clips/{idx}")
    def delete_clip(pid: str, idx: int):
        d = store.dir(pid)
        if store.status(pid).get("state") in ("queued", "running"):
            raise HTTPException(409, "This project is busy. Try again when it has finished.")
        with store.lock:
            man = manifest_of(d)
            if not 0 <= idx < len(man["clips"]):
                raise HTTPException(404, "Unknown clip")
            clip = man["clips"].pop(idx)
            for ext in (".mp4", ".srt", ".jpg"):
                (d / clip["file"]).with_suffix(ext).unlink(missing_ok=True)
            (d / "clips.json").write_text(json.dumps(man, indent=2, ensure_ascii=False))
        return {"ok": True}

    @app.post("/api/projects/{pid}/upload")
    def upload(pid: str, body: UploadIn):
        d = store.dir(pid)
        if not secret_file.exists():
            raise HTTPException(400, "Add your Google client_secret.json in Settings first.")
        if not local and not token_file.exists():
            raise HTTPException(400, "Connect YouTube in Settings first.")
        if body.privacy not in ("private", "unlisted", "public"):
            raise HTTPException(400, "Invalid privacy")
        if store.status(pid).get("state") in ("queued", "running"):
            raise HTTPException(409, "This project is busy. Try again when it has finished.")
        if not body.files:
            raise HTTPException(400, "Pick at least one clip.")

        def task(progress):
            from .upload import upload_folder
            progress("upload", 0.05, "Connecting to YouTube (a sign-in window may open on this computer)")
            upload_folder(d, secret_file, token_file, body.privacy, body.schedule or None, body.interval,
                          only=set(body.files), log=lambda m: progress("upload", 0.5, m.strip()),
                          interactive=local)
            progress("done", 1.0, "Upload finished")

        store.submit(pid, "upload", task)
        return {"ok": True}

    # ---- media files ---------------------------------------------------------
    @app.get("/files/{pid}/{name}")
    def files(pid: str, name: str, download: int = 0):
        d = store.dir(pid)
        p = (d / name).resolve()
        if p.parent != d or p.suffix not in (".mp4", ".srt", ".jpg") or not p.exists():
            raise HTTPException(404, "Not found")
        return FileResponse(p, filename=p.name if download else None)

    return app


def serve(host: str = "127.0.0.1", port: int = 8000, data: Path = Path("projects")) -> None:
    import uvicorn
    local = host in ("127.0.0.1", "localhost", "::1")
    if not local and not auth.enabled():
        raise SystemExit("Refusing to listen on a public address without a password. "
                         "Set APP_PASSWORD (and ideally SECRET_KEY), then start again.")
    print(f"AutoClipper is running on http://{host}:{port}" + ("" if local else " (password protected)"))
    uvicorn.run(create_app(data, local=local), host=host, port=port, log_level="warning",
                proxy_headers=True, forwarded_allow_ips="*")
