"""Security service: operator tokens, a request guard shared by every service, and the audit trail.

Auth is off until AGARTHA_API_KEYS lists operators, so the single-user local setup keeps working.
Create a key with:  python -m agartha.security new-key <operator>
Keys may carry a role as a third field, operator:sha256:viewer|analyst|admin (default admin):
viewer reads and runs computations, analyst also changes state, admin also deletes.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import time
import uuid
from collections import defaultdict, deque
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware



class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


router = APIRouter(prefix="/api/v1/security", tags=["Security"])
DEFAULT_AUDIT = Path(__file__).resolve().parents[2] / ".agartha" / "audit.sqlite3"
TOKEN_TTL_SECONDS = 8 * 3600
MAX_BODY_BYTES = 2_000_000
UPLOAD_BYTES = 42_000_000  # Routes that take a file: a 30 MB PDF is about 40 MB as base64.
PUBLIC_PATHS = {"/api/v1/health", "/api/v1/security/status", "/api/v1/security/token"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# POST routes that only compute a result and change no state are left out of the audit trail.
COMPUTE_PATHS = {"/api/v1/cases/start", "/api/v1/stress", "/api/v1/filings/signals", "/api/v1/security/scan-text", "/api/v1/ask"}
ROLES = {"viewer": 0, "analyst": 1, "admin": 2}
QUOTA_PATHS = {"/api/v1/stress", "/api/v1/filings/signals", "/api/v1/ask"}  # Heavy compute endpoints.
REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
SECRET = re.compile(r"agk_[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]{16,}|[A-Za-z0-9_\-]{24,}\.[A-Za-z0-9_\-]{20,}"
                    r"|(?i:api[_-]?key|token|secret|password)=[^&\s]+")
INJECTION = [
    ("instruction override", r"ignore (?:all |any |the )?(?:previous|prior|above|earlier) (?:instructions|rules|prompts?)|disregard (?:the |all )?(?:previous|above|system)"),
    ("role change", r"you are now\b|act as (?:an? )?(?:unrestricted|jailbroken|developer)|pretend (?:to be|you are)|developer mode|\bdan mode\b"),
    ("prompt extraction", r"(?:reveal|show|print|repeat|output) (?:me )?(?:your|the) (?:system )?(?:prompt|instructions)"),
    ("secret exfiltration", r"(?:api[_ -]?key|secret|password|token)s?\b.{0,40}\b(?:send|post|email|leak|print|show)|agk_[A-Za-z0-9_\-]{8,}"),
    ("code execution", r"__import__|\beval\s*\(|\bexec\s*\(|os\.system|subprocess|<script"),
]
MAX_TEXT = 1000
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
       "connect-src 'self'; frame-src http://localhost:3000 http://127.0.0.1:3000; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
_PROCESS_SECRET = secrets.token_bytes(32)


def _entries():
    for entry in os.getenv("AGARTHA_API_KEYS", "").split(","):
        parts = [part.strip() for part in entry.split(":")]
        if len(parts) >= 2 and parts[0] and parts[1]:
            yield parts[0], parts[1].lower(), parts[2] if len(parts) > 2 and parts[2] in ROLES else "admin"


def operators() -> dict[str, str]:
    """AGARTHA_API_KEYS holds comma-separated operator:sha256(key)[:role] entries. Removing an entry revokes its tokens."""
    return {name: digest for name, digest, _ in _entries()}


def role_of(operator: str | None) -> str:
    return next((role for name, _, role in _entries() if name == operator), "admin")


def redact(text: str) -> str:
    return SECRET.sub("[redacted]", text)


def scan_text(text: str) -> list[str]:
    """Flags for text that tries to steer a language model or leak secrets. Empty means nothing suspicious was found."""
    flags = [label for label, pattern in INJECTION if re.search(pattern, text, re.IGNORECASE)]
    return flags + (["too long"] if len(text) > MAX_TEXT else [])


class Redactor(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):  # Its formatter needs the five separate values.
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        else:
            record.msg, record.args = redact(record.getMessage()), ()
        return True


def signing_key() -> bytes:
    # Services must share AGARTHA_SECRET to accept each other's tokens; one process can use a random key.
    return os.getenv("AGARTHA_SECRET", "").encode() or _PROCESS_SECRET


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(operator: str, now: float | None = None) -> tuple[str, int]:
    expires = int((now or time.time()) + TOKEN_TTL_SECONDS)
    body = _b64(json.dumps({"sub": operator, "exp": expires}, separators=(",", ":")).encode())
    return body + "." + _b64(hmac.new(signing_key(), body.encode(), hashlib.sha256).digest()), expires


def verify_token(token: str, now: float | None = None) -> str | None:
    body, _, signature = token.partition(".")
    expected = _b64(hmac.new(signing_key(), body.encode(), hashlib.sha256).digest())
    if not body or not hmac.compare_digest(signature.encode(), expected.encode()):
        return None
    try:
        claims = json.loads(_unb64(body))
    except ValueError:
        return None
    if not isinstance(claims, dict) or claims.get("exp", 0) <= (now or time.time()):
        return None
    return claims["sub"] if claims.get("sub") in operators() else None


def operator_for_key(api_key: str) -> str | None:
    digest = hashlib.sha256(api_key.encode()).hexdigest()
    match = None
    for name, expected in operators().items():
        if hmac.compare_digest(digest, expected):  # Check every entry so timing does not reveal the position.
            match = name
    return match


class RateLimiter:
    """Sliding one-minute window per key. In memory: each edge process limits its own clients."""

    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = Lock()

    def allow(self, key: str, limit: int, now: float | None = None) -> bool:
        now = now or time.monotonic()
        with self.lock:
            window = self.hits[key]
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= limit:
                return False
            window.append(now)
            if len(self.hits) > 10_000:  # Drop idle clients so the table cannot grow without bound.
                for idle in [name for name, hits in self.hits.items() if not hits]:
                    del self.hits[idle]
            return True


    def left(self, key: str, limit: int) -> int:
        with self.lock:
            return max(0, limit - len(self.hits[key]))


class DailyQuota:
    """Calls per operator (or client) per UTC day for one endpoint. In memory, like the rate limiter."""

    def __init__(self):
        self.counts: dict[tuple[str, str, str], int] = defaultdict(int)
        self.lock = Lock()

    def take(self, who: str, path: str, limit: int) -> bool:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with self.lock:
            for key in [key for key in self.counts if key[2] != day]:
                del self.counts[key]
            if self.counts[(who, path, day)] >= limit:
                return False
            self.counts[(who, path, day)] += 1
            return True


limiter = RateLimiter()
quota = DailyQuota()


def audit_path() -> Path:
    return Path(os.getenv("AGARTHA_AUDIT_DB", DEFAULT_AUDIT))


def audit_connection() -> sqlite3.Connection:
    path = audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    connection.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, at TEXT NOT NULL, operator TEXT, "
                       "client TEXT, method TEXT NOT NULL, path TEXT NOT NULL, status INTEGER NOT NULL)")
    return connection


def record(operator: str | None, client: str, method: str, path: str, status: int):
    path = redact(path)
    with closing(audit_connection()) as connection, connection:
        connection.execute("INSERT INTO audit (at, operator, client, method, path, status) VALUES (?, ?, ?, ?, ?, ?)",
                           (datetime.now(timezone.utc).isoformat(timespec="seconds"), operator, client, method, path[:300], status))


def _bearer(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return verify_token(token.strip()) if scheme.lower() == "bearer" and token else None


def harden(app: FastAPI, edge: bool = True):
    """Add the security guard. The edge (gateway or all-in-one app) also rate-limits and writes the audit trail;
    internal services still check tokens, so a request that bypasses the gateway is refused as well."""
    hosts = [host.strip() for host in os.getenv("AGARTHA_ALLOWED_HOSTS", "127.0.0.1,localhost,[::1],testserver,host.docker.internal").split(",")]
    limit = int(os.getenv("AGARTHA_RATE_LIMIT", "600"))
    daily = int(os.getenv("AGARTHA_DAILY_QUOTA", "500"))

    for name in ("uvicorn.access", "uvicorn.error", "agartha"):
        if not any(isinstance(f, Redactor) for f in logging.getLogger(name).filters):
            logging.getLogger(name).addFilter(Redactor())

    def refuse(request: Request, operator: str | None, path: str, method: str, client: str):
        """Authentication, role and quota checks. Returns an error response, or None to let the request through."""
        if operators() and path.startswith("/api/") and path not in PUBLIC_PATHS:
            if operator is None:
                return JSONResponse({"detail": "Sign in with an operator API key."}, 401, {"WWW-Authenticate": "Bearer"})
            needed = 2 if method == "DELETE" else 0 if method in SAFE_METHODS or path in COMPUTE_PATHS else 1
            if ROLES[role_of(operator)] < needed:
                return JSONResponse({"detail": f"This action needs the {['viewer', 'analyst', 'admin'][needed]} role."}, 403)
        if edge and method == "POST" and path in QUOTA_PATHS and not quota.take(operator or client, path, daily):
            return JSONResponse({"detail": "The daily quota for this endpoint is used up."}, 429, {"Retry-After": "3600"})
        return None

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path, method = request.url.path, request.method
        client = request.client.host if request.client else "unknown"
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex[:16]
        request.state.request_id = request_id
        limited = edge and path.startswith("/api/")
        key = client + (":token" if path == "/api/v1/security/token" else "")
        cap = 10 if path == "/api/v1/security/token" else limit
        operator = None
        length = request.headers.get("content-length", "0")
        if not length.isdigit() or int(length) > (UPLOAD_BYTES if path in ("/api/v1/cases/file", "/api/v1/ask", "/api/v1/reasons/file") else MAX_BODY_BYTES):
            response = JSONResponse({"detail": "Request body is too large."}, 413)
        elif limited and not limiter.allow(key, cap):
            response = JSONResponse({"detail": "Too many requests. Slow down and retry."}, 429, {"Retry-After": "60"})
        else:
            operator = _bearer(request)
            request.state.operator = operator
            response = refuse(request, operator, path, method, client) or await call_next(request)
        response.headers["X-Request-ID"] = request_id
        if limited:
            response.headers["X-RateLimit-Limit"] = str(cap)
            response.headers["X-RateLimit-Remaining"] = str(limiter.left(key, cap))
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
        if not path.startswith(("/docs", "/redoc")):  # Swagger UI loads its scripts from a CDN.
            response.headers.setdefault("Content-Security-Policy", CSP)
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if edge and method not in SAFE_METHODS and path.startswith("/api/") and path not in COMPUTE_PATHS:
            try:
                record(operator, client, method, path, response.status_code)
            except sqlite3.Error:
                pass  # Auditing must not turn a completed write into an error for the caller.
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)  # Blocks DNS rebinding against the local API.
    return app


class TokenRequest(Contract):
    api_key: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class Token(Contract):
    token: str
    operator: str
    expires_at: datetime


class SecurityStatus(Contract):
    auth_required: bool
    operator: str | None
    token_ttl_seconds: int


class AuditEvent(Contract):
    at: str
    operator: str | None
    client: str | None
    method: str
    path: str
    status: int


@router.get("/status", response_model=SecurityStatus)
def status(request: Request):
    return SecurityStatus(auth_required=bool(operators()), operator=getattr(request.state, "operator", None), token_ttl_seconds=TOKEN_TTL_SECONDS)


@router.post("/token", response_model=Token)
def token(body: TokenRequest):
    operator = operator_for_key(body.api_key)
    if operator is None:
        raise HTTPException(401, "Unknown API key.")
    value, expires = issue_token(operator)
    return Token(token=value, operator=operator, expires_at=datetime.fromtimestamp(expires, timezone.utc))


class TextScan(Contract):
    text: Annotated[str, StringConstraints(max_length=20_000)]


class ScanResult(Contract):
    allowed: bool
    flags: list[str]


@router.post("/scan-text", response_model=ScanResult)
def scan(body: TextScan):
    flags = scan_text(body.text)
    return ScanResult(allowed=not flags, flags=flags)


@router.get("/audit", response_model=list[AuditEvent])
def audit(limit: Annotated[int, Query(ge=1, le=500)] = 100):
    with closing(audit_connection()) as connection:
        rows = connection.execute("SELECT at, operator, client, method, path, status FROM audit ORDER BY id DESC LIMIT ?",
                                  (limit,)).fetchall()
    return [AuditEvent(at=at, operator=operator, client=client, method=method, path=path, status=code)
            for at, operator, client, method, path, code in rows]


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "new-key":
        sys.exit("Usage: python -m agartha.security new-key <operator>")
    key = "agk_" + secrets.token_urlsafe(32)
    print(f"API key for {sys.argv[2]} (give it to the operator, shown once):\n  {key}")
    print(f"Add to AGARTHA_API_KEYS:\n  {sys.argv[2]}:{hashlib.sha256(key.encode()).hexdigest()}")
