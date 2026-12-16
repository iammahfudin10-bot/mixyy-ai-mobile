"""Login multi-user: PBKDF2 (hashlib, tanpa dependency baru) + token sesi acak yang di-hash di DB."""
import hashlib
import hmac
import os
import re
import secrets
import time

from fastapi import HTTPException, Request

from . import office_db as odb

ITER = 260_000
USERNAME_RE = re.compile(r"^[a-z0-9_.]{3,32}$")
_fails: dict = {}   # (username, ip) -> [timestamps]


def hash_password(pw):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, ITER)
    return f"pbkdf2${ITER}${salt.hex()}${dk.hex()}"


def verify_password(pw, stored):
    try:
        _, it, salt, dk = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(calc.hex(), dk)
    except Exception:
        return False


def _th(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(user_id):
    token = secrets.token_urlsafe(32)
    odb.create_session(_th(token), user_id)
    return token


def check_username(u):
    u = (u or "").strip().lower()
    if not USERNAME_RE.match(u):
        raise HTTPException(400, "Username 3-32 karakter: huruf kecil, angka, titik, atau underscore.")
    return u


def check_password(p):
    if not p or len(p) < 8 or len(p) > 128:
        raise HTTPException(400, "Password minimal 8 karakter.")
    return p


def throttle_check(username, ip):
    now = time.time()
    k = (username, ip)
    recent = [t for t in _fails.get(k, []) if now - t < 300]
    _fails[k] = recent
    if len(recent) >= 6:
        raise HTTPException(429, "Terlalu banyak percobaan gagal. Coba lagi 5 menit lagi.")


def throttle_fail(username, ip):
    _fails.setdefault((username, ip), []).append(time.time())


def registration_open():
    return os.getenv("ALLOW_REGISTRATION", "1") != "0"


def current_user(request: Request):
    """Dependency: baca 'Authorization: Bearer <token>'."""
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer "):
        raise HTTPException(401, "Belum login.")
    user = odb.get_session_user(_th(h[7:].strip()))
    if not user:
        raise HTTPException(401, "Sesi habis, silakan login lagi.")
    return user


def token_hash_from_request(request: Request):
    h = request.headers.get("Authorization", "")
    return _th(h[7:].strip()) if h.startswith("Bearer ") else None
