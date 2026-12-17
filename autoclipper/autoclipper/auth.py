"""Password login for the hosted web app.

Set APP_PASSWORD to turn it on. A signed cookie keeps you logged in for 30 days; changing the
password (or SECRET_KEY) logs everyone out. Repeated wrong passwords from one address are
locked out for 10 minutes.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time

COOKIE = "ac_session"
MAX_AGE = 30 * 24 * 3600
_fails: dict[str, list[float]] = {}


def password() -> str:
    return os.environ.get("APP_PASSWORD", "")


def enabled() -> bool:
    return bool(password())


def _key() -> bytes:
    return hashlib.sha256(f"autoclipper:{password()}:{os.environ.get('SECRET_KEY', '')}".encode()).digest()


def make_token() -> str:
    exp = str(int(time.time()) + MAX_AGE)
    return f"{exp}.{hmac.new(_key(), exp.encode(), hashlib.sha256).hexdigest()}"


def valid(token: str | None) -> bool:
    if not enabled():
        return True
    if not token or "." not in token:
        return False
    exp, sig = token.split(".", 1)
    good = hmac.new(_key(), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good) and exp.isdigit() and int(exp) > time.time()


def locked(ip: str) -> bool:
    now = time.time()
    _fails[ip] = [t for t in _fails.get(ip, []) if now - t < 600]
    return len(_fails[ip]) >= 8


def check(ip: str, attempt: str) -> bool:
    ok = enabled() and hmac.compare_digest(attempt.encode(), password().encode())
    if not ok:
        _fails.setdefault(ip, []).append(time.time())
        time.sleep(0.5)
    else:
        _fails.pop(ip, None)
    return ok


LOGIN_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>AutoClipper · Sign in</title>
<meta name="theme-color" content="#0b0c0e"><link rel="manifest" href="/manifest.webmanifest"><link rel="icon" href="/icon.svg">
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0c0e;color:#ecebe6;font:16px/1.5 "Inter",system-ui,sans-serif;padding:20px;box-sizing:border-box}
form{width:min(360px,100%);background:#121317;border:1px solid #24272e;border-radius:14px;padding:26px}
.b{display:flex;gap:10px;align-items:center;font-weight:700;font-size:18px;margin-bottom:18px}
.l{width:28px;height:28px;border-radius:8px;background:#ffd23f;position:relative}
.l:after{content:"";position:absolute;left:11px;top:8px;border-left:9px solid #1a1500;border-top:6px solid transparent;border-bottom:6px solid transparent}
input{width:100%;box-sizing:border-box;background:#0b0c0e;border:1px solid #30343c;border-radius:10px;padding:12px;color:inherit;font:inherit;outline:none}
input:focus{border-color:#ffd23f}
button{width:100%;margin-top:12px;padding:12px;border:0;border-radius:10px;background:#ffd23f;color:#1a1500;font:inherit;font-weight:650;cursor:pointer}
p{color:#ff8a7e;font-size:14px;min-height:1.5em;margin:10px 0 0}
</style></head><body>
<form id="f"><div class="b"><span class="l"></span>AutoClipper</div>
<input type="password" id="pw" placeholder="Password" autocomplete="current-password" autofocus>
<button>Sign in</button><p id="e"></p></form>
<script>
document.getElementById("f").onsubmit = async e => {
  e.preventDefault();
  const r = await fetch("/login", {method: "POST", headers: {"Content-Type": "application/json", "X-AutoClipper": "1"},
    body: JSON.stringify({password: document.getElementById("pw").value})});
  if (r.ok) location.href = "/"; else document.getElementById("e").textContent = (await r.json()).detail;
};
</script></body></html>"""
