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
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import pipeline

STATIC = Path(__file__).parent / "static"
ID_RE = re.compile(r"^[a-z0-9-]{6,64}$")
ALLOWED_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mp3", ".m4a", ".wav"}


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


def create_app(data: Path) -> FastAPI:
    store = Store(data)
    app = FastAPI(title="AutoClipper", docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Changes must come from our own page: the custom header forces browsers to run a
        # CORS preflight, which this server never approves, so other websites can't post here.
        if request.method in ("POST", "PATCH", "PUT", "DELETE") and request.headers.get("x-autoclipper") != "1":
            return JSONResponse({"detail": "Missing X-AutoClipper header"}, status_code=403)
        return await call_next(request)
    secret_file = store.root / "client_secret.json"
    token_file = store.root / "token.json"

    # ---- UI ----------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    # ---- settings ------------------------------------------------------------
    @app.get("/api/settings")
    def settings():
        return {"ai_available": pipeline.ai_available(),
                "youtube_secret": secret_file.exists(), "youtube_connected": token_file.exists(),
                "data_dir": str(store.root)}

    @app.post("/api/settings/anthropic-key")
    def set_key(body: KeyIn):
        key = body.key.strip()
        if key:
            os.environ["ANTHROPIC_API_KEY"] = key  # this server process only; never written to disk
        else:
            os.environ.pop("ANTHROPIC_API_KEY", None)
        return settings()

    @app.post("/api/settings/youtube-secret")
    async def set_secret(file: UploadFile = File(...)):
        raw = await file.read()
        try:
            data = json.loads(raw)
            assert "installed" in data or "web" in data
        except Exception:
            raise HTTPException(400, "That isn't a Google OAuth client file (client_secret.json).")
        secret_file.write_bytes(raw)
        return settings()

    @app.delete("/api/settings/youtube-token")
    def disconnect_youtube():
        token_file.unlink(missing_ok=True)
        return settings()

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
                          only=set(body.files), log=lambda m: progress("upload", 0.5, m.strip()))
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
    print(f"AutoClipper is running: open http://{host}:{port} in your browser")
    uvicorn.run(create_app(data), host=host, port=port, log_level="warning")
