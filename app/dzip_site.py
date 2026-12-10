"""공개 사이트 · 웹 채팅 API · 관리자 API · 카카오 스킬을 한 포트에서 처리하는 서버.

    python -B -X utf8 dzip_site.py --port 8790 [--web-sol] [--key-stdin]

- 운영: `ops/serve_channel.py`가 `serve(8767, key, Skill(allow_sol=True), web_sol=...)`를 부릅니다.
- 로컬 미리보기: 키를 주지 않으면 임시 키로 `/kakao/skill`을 잠급니다.
- `--engine http://127.0.0.1:18766`이면 웹 채팅을 운영 상담 엔진의 /kakao/skill로 중계하고(`dzip_relay`),
  없으면 `dzip_mock.MockSkill`로 화면을 돌립니다.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from collections import deque
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from dzip_admin import COOKIE, AdminAuth, cookie_header
from dzip_config import ConfigError, RuntimeConfig
from dzip_library import Library
from dzip_updater import Updater

APP_DIR = Path(__file__).resolve().parent
SITE_DIR = APP_DIR / "site"
SETTINGS_FILE = APP_DIR / "dzip-settings.json"

AI = "AI 답변 받기"
POLL = "답변 확인"
POLLS = (POLL, "분석 상태 확인")  # 목업 · 운영 엔진
RESET = "다른 공고 찾기"

MAX_BODY = 65_536
ADMIN_POSTS = ("/api/admin/settings/llm", "/api/admin/settings/autorag", "/api/admin/settings/updates",
               "/api/admin/llm/test", "/api/admin/updates/run")
STATIC_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
}
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://static.cloudflareinsights.com",
    "style-src 'self' https://fonts.googleapis.com https://cdn.jsdelivr.net",
    "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net",
    "img-src 'self' data:",
    "connect-src 'self' https://cloudflareinsights.com",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "object-src 'none'",
])

WEB_PER_MIN = 20
POLL_PER_MIN = 60
MAX_TRACKED = 5000


def load_settings() -> dict:
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


class Limiter:
    """키별 슬라이딩 윈도 횟수 제한. 추적 키는 최대 MAX_TRACKED개."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                if len(self._hits) >= MAX_TRACKED:
                    stale = min(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0)
                    del self._hits[stale]
                q = self._hits[key] = deque()
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True


def to_web(resp: dict) -> dict:
    """카카오 스킬 응답 → 웹 채팅 응답 {text, quickReplies[{label,text,extra}]}"""
    template = (resp or {}).get("template") or {}
    texts = [o["simpleText"]["text"] for o in template.get("outputs", []) if isinstance(o, dict) and "simpleText" in o]
    quick = [
        {"label": q.get("label", ""), "text": q.get("messageText") or q.get("label", ""), "extra": q.get("extra")}
        for q in template.get("quickReplies", []) or []
    ]
    return {"text": "\n\n".join(texts), "quickReplies": quick}


def _plain(label: str) -> str:
    return re.sub(r"^[^\w\[]+", "", label or "").strip()


def channel_of(user: str) -> str:
    if user.startswith("web:"):
        return "web"
    if user.startswith("admin:"):
        return "admin"
    return "kakao"


def short_key(user: str) -> str:
    return hashlib.sha256(user.encode("utf-8")).hexdigest()[:8]


class Site:
    def __init__(self, key: str, skill, web_sol: bool = False, library: Library | None = None, settings: dict | None = None):
        self.key = key
        self.skill = skill
        self.web_sol = web_sol
        self.lib = library or getattr(skill, "lib", None) or Library()
        self.settings = settings if settings is not None else load_settings()
        self.auth = AdminAuth()
        self.config = RuntimeConfig()
        self.config.apply_env()
        self.updater = Updater(self.config, on_done=self._after_update)
        self._admin_mode: dict[str, str] = {}
        if hasattr(skill, "mode_for"):
            skill.mode_for = self.mode_for
        if hasattr(skill, "config"):
            skill.config = self.config
        self.started = time.time()
        self.skill_calls = 0
        self.web_messages = 0
        self.web_limit = Limiter(WEB_PER_MIN, 60)
        self.poll_limit = Limiter(POLL_PER_MIN, 60)
        self.web_sol_hourly = int(os.environ.get("DZIP_WEB_SOL_HOURLY") or 60)
        self.web_sol_limit = Limiter(self.web_sol_hourly, 3600)
        self.test_limit = Limiter(5, 60)
        self._overview_cache: tuple[str, dict] | None = None
        self._last_reload = 0.0
        self._lock = threading.Lock()

    # ---- AI 모델 선택 ----

    def mode_for(self, user: str) -> str:
        ch = channel_of(user)
        if ch == "admin":
            return self._admin_mode.get(user) or self.config.channel_mode("web")
        return self.config.channel_mode(ch)

    def web_ai(self) -> bool:
        return bool(self.web_sol) or self.config.channel_mode("web") != "off"

    def _after_update(self) -> None:
        self._last_reload = 0.0
        self.lib.maybe_reload()
        self._overview_cache = None

    # ---- 데이터 ----

    def library(self) -> Library:
        now = time.time()
        if now - self._last_reload > 10:
            self._last_reload = now
            self.lib.maybe_reload()
        return self.lib

    def kakao_info(self) -> dict:
        k = self.settings.get("kakao") or {}
        return {key: k.get(key, "") for key in ("name", "searchId", "url")}

    def base_url(self) -> str:
        return (self.settings.get("site") or {}).get("baseUrl", "")

    def overview(self) -> dict:
        lib = self.library()
        gen = lib.generation.get("id") or ""
        cached = self._overview_cache
        if cached and cached[0] == gen and gen:
            return {**cached[1], "chat": {"aiAnswers": self.web_ai()}}
        data = {
            "generation": gen,
            "counts": lib.counts(),
            "period": {k: lib.generation.get(k, "") for k in ("start", "end", "fetchedAt")},
            "docs": lib.list(),
            "kakao": self.kakao_info(),
            "baseUrl": self.base_url(),
        }
        self._overview_cache = (gen, data)
        return {**data, "chat": {"aiAnswers": self.web_ai()}}

    def dashboard(self) -> dict:
        lib = self.library()
        conv = {"kakao": 0, "web": 0, "admin": 0, "busy": 0}
        for c in self._sessions():
            conv[channel_of(c["user"])] += 1
            conv["busy"] += 1 if c.get("busy") else 0
        k = self.settings.get("kakao") or {}
        base = self.base_url()
        return {
            "generation": lib.generation,
            "counts": lib.counts(),
            "appDir": str(APP_DIR),
            "refreshCommand": "python -B -X utf8 dzip.py refresh",
            "server": {
                "startedAt": datetime.fromtimestamp(self.started).strftime("%Y-%m-%d %H:%M"),
                "uptimeSeconds": int(time.time() - self.started),
                "kakaoSol": {"on": self.config.channel_mode("kakao") != "off", "model": self._mode_label("kakao")},
                "webSol": {"on": self.web_ai(), "hourly": self.web_sol_hourly, "model": self._mode_label("web")},
                "autoUpdate": self.updater.next_run(self.config.get()["updates"]),
                "skillCalls": self.skill_calls,
                "webMessages": self.web_messages,
                "mockSkill": type(self.skill).__name__ == "MockSkill",
                "engineRelay": type(self.skill).__name__ == "RelaySkill",
            },
            "conversations": conv,
            "kakao": {
                "name": k.get("name", ""), "searchId": k.get("searchId", ""), "url": k.get("url", ""),
                "botId": k.get("botId", ""), "skillUrl": f"{base}/kakao/skill" if base else "",
                "centerUrl": k.get("centerUrl", ""),
            },
        }

    def _mode_label(self, channel: str) -> str:
        cfg = self.config.get()["llm"]["providers"]
        if type(self.skill).__name__ == "RelaySkill":  # 운영 엔진 중계: AI 답변은 엔진(Sol)이 만듦
            return f"운영 엔진 · {cfg['sol']['model']}"
        return {"sol": cfg["sol"]["model"], "qwen": cfg["qwen"]["model"],
                "compare": f"{cfg['sol']['model']} + {cfg['qwen']['model']} 비교", "off": "사용 안 함"}[self.config.channel_mode(channel)]

    def _sessions(self) -> list[dict]:
        fn = getattr(self.skill, "sessions", None)
        try:
            return list(fn()) if fn else []
        except Exception:  # 엔진 쪽 오류가 관리자 화면을 막지 않게
            return []

    def conversations(self) -> dict:
        items = []
        for c in self._sessions():
            items.append({
                "user": short_key(c["user"]),
                "channel": channel_of(c["user"]),
                "title": c.get("title"),
                "busy": bool(c.get("busy")),
                "pages": int(c.get("pages") or 0),
                "ageSeconds": float(c.get("ageSeconds") or 0),
            })
        return {"items": items}

    def conversation(self, short: str) -> dict | None:
        fn = getattr(self.skill, "session", None)
        for c in self._sessions():
            if short_key(c["user"]) == short and fn:
                detail = fn(c["user"]) or {}
                return {"user": short, "channel": channel_of(c["user"]), **detail}
        return None

    # ---- 대화 ----

    def chat(self, user: str, text: str, extra, *, channel: str, ip: str = "") -> tuple[int, dict]:
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000:
            return 400, {"error": "메시지는 1~1,000자로 보내 주세요."}
        if extra is not None and not isinstance(extra, dict):
            return 400, {"error": "extra 형식이 맞지 않아요."}
        text = text.strip()
        is_poll = _plain(text) in POLLS
        if channel == "web":
            limiter = self.poll_limit if is_poll else self.web_limit
            if not limiter.allow(ip or "-"):
                return 429, {"error": "메시지를 너무 자주 보냈어요. 잠시 뒤에 다시 보내 주세요."}
            if _plain(text) == AI:
                if not self.web_ai():
                    return 200, {"text": "‘AI 답변 받기’는 카카오톡 채널에서 쓸 수 있어요.", "quickReplies": [{"label": RESET, "text": RESET, "extra": None}]}
                if not self.web_sol_limit.allow("all"):
                    return 200, {"text": "지금은 AI 답변 요청이 많아요. 잠시 뒤에 다시 눌러 주시거나 카카오톡 채널을 이용해 주세요.", "quickReplies": [{"label": RESET, "text": RESET, "extra": None}]}
            with self._lock:
                self.web_messages += 1
        try:
            resp = self.skill.turn(user, text, extra)
        except Exception as e:  # noqa: BLE001
            print(f"[skill] {type(e).__name__}: {e}", file=sys.stderr)
            return 503, {"error": "답변을 만들지 못했어요. 잠시 뒤에 다시 시도해 주세요."}
        out = to_web(resp)
        if channel == "web" and not self.web_ai():
            out["quickReplies"] = [q for q in out["quickReplies"] if _plain(q["label"]) != AI]
        return 200, out

    def kakao_skill(self, headers, body: bytes) -> tuple[int, dict]:
        got = headers.get("X-Dzip-Skill-Key") or ""
        if not self.key or not hmac.compare_digest(got.encode(), self.key.encode()):
            return 403, {"error": "스킬 키가 맞지 않아요."}
        try:
            req = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return 400, {"error": "JSON 형식이 아니에요."}
        bot_id = str(((req.get("bot") or {}).get("id")) or "")
        expected = (self.settings.get("kakao") or {}).get("botId", "")
        if not expected or bot_id not in (expected, expected + "!"):
            return 403, {"error": "등록되지 않은 봇이에요."}
        ur = req.get("userRequest") or {}
        uid = str(((ur.get("user") or {}).get("id")) or "")
        utterance = str(ur.get("utterance") or "")
        if not 1 <= len(uid) <= 300 or not 1 <= len(utterance) <= 1000:
            return 400, {"error": "사용자 ID나 발화가 비었거나 너무 길어요."}
        block = str(((ur.get("block") or {}).get("name")) or "")
        if block and block == (self.settings.get("kakao") or {}).get("welcomeBlock"):
            utterance = "웰컴"
        extra = (req.get("action") or {}).get("clientExtra")
        if extra is not None and not isinstance(extra, dict):
            return 400, {"error": "clientExtra 형식이 맞지 않아요."}
        with self._lock:
            self.skill_calls += 1
        try:
            return 200, self.skill.turn(f"{bot_id.rstrip('!')}\0{uid}", utterance.strip(), extra or {})
        except Exception as e:  # noqa: BLE001
            print(f"[skill] {type(e).__name__}: {e}", file=sys.stderr)
            return 200, {"version": "2.0", "template": {"outputs": [{"simpleText": {"text": "잠시 문제가 생겼어요. 조금 뒤에 다시 보내 주세요."}}]}}


class Handler(BaseHTTPRequestHandler):
    site: Site = None  # serve()에서 채움
    server_version = "dzip"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # ---- 공통 ----

    def log_message(self, fmt, *args):  # noqa: N802
        sys.stderr.write(f"[{datetime.now():%H:%M:%S}] {self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}\n")

    def client_ip(self) -> str:
        ip = self.client_address[0]
        cf = self.headers.get("CF-Connecting-IP")
        if cf and ip in ("127.0.0.1", "::1"):
            return cf.strip()[:64]
        return ip

    def is_https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto") == "https" or "https" in (self.headers.get("CF-Visitor") or "")

    def _common_headers(self):
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("X-Frame-Options", "DENY")

    def send_body(self, status: int, body: bytes, ctype: str, cache: str = "no-store", extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self._common_headers()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status: int, data, extra: dict | None = None):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_body(status, body, "application/json; charset=utf-8", "no-store", extra)

    def error(self, status: int, message: str):
        self.send_json(status, {"error": message})

    def read_json(self):
        """POST 본문 검사 후 dict 반환. 실패하면 응답을 보내고 None."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self.error(415, "Content-Type은 application/json이어야 해요.")
            return None
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.error(403, "다른 사이트에서 보낸 요청은 받지 않아요.")
            return None
        origin = self.headers.get("Origin")
        if origin and origin != "null":
            host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").lower()
            if urlsplit(origin).netloc.lower() != host:
                self.error(403, "다른 사이트에서 보낸 요청은 받지 않아요.")
                return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if not 1 <= length <= MAX_BODY:
            self.error(400, "요청 본문이 비었거나 너무 커요.")
            return None
        raw = self.rfile.read(length)
        self._raw = raw
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self.error(400, "JSON 형식이 아니에요.")
            return None
        if not isinstance(data, dict):
            self.error(400, "JSON 객체로 보내 주세요.")
            return None
        return data

    def admin_token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = cookies.SimpleCookie()
        try:
            jar.load(raw)
        except cookies.CookieError:
            return None
        return jar[COOKIE].value if COOKIE in jar else None

    def require_admin(self) -> str | None:
        token = self.admin_token()
        if not self.site.auth.check(token):
            self.error(401, "로그인이 필요해요.")
            return None
        return token

    # ---- GET ----

    def do_HEAD(self):  # noqa: N802
        self.do_GET()

    def do_GET(self):  # noqa: N802
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        site = self.site

        if path == "/health":
            return self.send_json(200, {"service": "dzip-kakao"})
        if path in ("/", "/index.html"):
            return self.static(SITE_DIR / "index.html", "no-cache")
        if path in ("/admin", "/admin/"):
            return self.static(SITE_DIR / "admin.html", "no-cache")
        if m := re.fullmatch(r"/(assets|brand)/([^/]+)", path):
            name = m.group(2)
            if not STATIC_NAME.fullmatch(name) or Path(name).suffix not in STATIC_TYPES:
                return self.error(404, "파일이 없어요.")
            return self.static(SITE_DIR / m.group(1) / name, "public, max-age=300")

        if path == "/api/public/overview":
            return self.send_json(200, site.overview())
        if path == "/api/public/qr.svg":
            which = "qr-site.svg" if (query.get("url") or [""])[0] == "site" else "qr-channel.svg"
            return self.static(SITE_DIR / which, "public, max-age=300")
        if m := re.fullmatch(r"/api/public/docs/([A-Za-z0-9-]{1,40})/(text|raw)", path):
            doc_id, kind = m.groups()
            lib = site.library()
            doc = lib.get(doc_id)
            if not doc:
                return self.error(404, "문서를 찾지 못했어요.")
            if kind == "text":
                return self.send_json(200, {"id": doc_id, "title": doc["title"], "pages": lib.pages(doc_id)})
            try:
                index = int((query.get("file") or ["0"])[0])
            except ValueError:
                index = -1
            file_path = lib.raw_path(doc_id, index)
            if not file_path:
                return self.error(404, "원본 파일이 아직 없어요." if lib.mock else "원본 파일을 찾지 못했어요.")
            name = doc["files"][index].get("name") or file_path.name
            ctype = "application/pdf" if file_path.suffix.lower() == ".pdf" else "application/octet-stream"
            return self.send_body(200, file_path.read_bytes(), ctype, "public, max-age=3600",
                                  {"Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}"})

        if path == "/api/admin/me":
            return self.send_json(200, {"admin": site.auth.check(self.admin_token()), "configured": site.auth.configured()})
        if path.startswith("/api/admin/"):
            if not self.require_admin():
                return
            if path == "/api/admin/dashboard":
                return self.send_json(200, site.dashboard())
            if path == "/api/admin/docs":
                cat = (query.get("category") or ["notice"])[0]
                if cat not in ("notice", "law"):
                    return self.error(400, "category는 notice 또는 law예요.")
                return self.send_json(200, {"docs": site.library().list(cat)})
            if path == "/api/admin/settings":
                return self.send_json(200, {**site.config.public(), "engineRelay": type(site.skill).__name__ == "RelaySkill"})
            if path == "/api/admin/autorag/yaml":
                return self.send_json(200, {"yaml": site.config.autorag_yaml()})
            if path == "/api/admin/updates":
                return self.send_json(200, site.updater.status())
            if path == "/api/admin/conversations":
                user = (query.get("user") or [""])[0]
                if user:
                    detail = site.conversation(user)
                    return self.send_json(200, detail) if detail else self.error(404, "대화가 끝났거나 없어요.")
                return self.send_json(200, site.conversations())
        return self.error(404, "찾는 주소가 없어요.")

    def static(self, file: Path, cache: str):
        try:
            body = file.read_bytes()
        except OSError:
            return self.error(404, "파일이 없어요.")
        self.send_body(200, body, STATIC_TYPES.get(file.suffix, "application/octet-stream"), cache)

    # ---- POST ----

    def do_POST(self):  # noqa: N802
        path = urlsplit(self.path).path
        site = self.site

        if path == "/kakao/skill":
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return self.error(415, "Content-Type은 application/json이어야 해요.")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if not 1 <= length <= MAX_BODY:
                return self.error(400, "요청 본문이 비었거나 너무 커요.")
            status, data = site.kakao_skill(self.headers, self.rfile.read(length))
            return self.send_json(status, data)

        if path not in ("/api/chat/message", "/api/admin/login", "/api/admin/logout", "/api/admin/chat") and path not in ADMIN_POSTS:
            return self.error(404, "찾는 주소가 없어요.")
        data = self.read_json()
        if data is None:
            return

        if path == "/api/chat/message":
            sid = str(data.get("sid") or "")
            if not re.fullmatch(r"[0-9a-f]{32}", sid):
                return self.error(400, "세션 값이 올바르지 않아요.")
            status, out = site.chat(f"web:{sid}", data.get("text"), data.get("extra"), channel="web", ip=self.client_ip())
            return self.send_json(status, out)

        if path == "/api/admin/login":
            token, status, message = site.auth.login(self.client_ip(), str(data.get("password") or ""))
            if not token:
                return self.error(status, message)
            return self.send_json(200, {"admin": True}, {"Set-Cookie": cookie_header(token, self.is_https())})

        if path == "/api/admin/logout":
            site.auth.logout(self.admin_token())
            return self.send_json(200, {"admin": False}, {"Set-Cookie": cookie_header("", self.is_https(), clear=True)})

        if path == "/api/admin/chat":
            token = self.require_admin()
            if not token:
                return
            user = "admin:" + hashlib.sha256(token.encode()).hexdigest()[:16]
            model = data.get("model")
            if model in ("sol", "qwen", "compare", "off"):
                site._admin_mode[user] = model
            else:
                site._admin_mode.pop(user, None)
            status, out = site.chat(user, data.get("text"), data.get("extra"), channel="admin")
            return self.send_json(status, out)

        if path in ADMIN_POSTS:
            if not self.require_admin():
                return
            try:
                if path == "/api/admin/settings/llm":
                    site.config.update_llm(data)
                elif path == "/api/admin/settings/autorag":
                    site.config.update_autorag(data)
                elif path == "/api/admin/settings/updates":
                    site.config.update_updates(data)
                elif path == "/api/admin/llm/test":
                    from dzip_llm import LLMError, ping
                    if not site.test_limit.allow("all"):
                        return self.error(429, "연결 확인은 1분에 5번까지예요.")
                    try:
                        return self.send_json(200, {"ok": True, **ping(site.config.qwen())})
                    except LLMError as e:
                        return self.send_json(200, {"ok": False, "error": str(e)})
                elif path == "/api/admin/updates/run":
                    ok, message = site.updater.run_now()
                    return self.send_json(200 if ok else 409, {"ok": ok, "message": message, "error": None if ok else message, **site.updater.status()})
            except ConfigError as e:
                return self.error(400, str(e))
            site._overview_cache = None
            return self.send_json(200, site.config.public())


def default_skill(engine: str = "", key: str = ""):
    """운영: --engine 주소가 있으면 상담 엔진의 /kakao/skill로 중계. 없으면 목업."""
    if engine:
        from dzip_relay import RelaySkill
        bot = os.environ.get("DZIP_BOT_ID") or (load_settings().get("kakao") or {}).get("botId", "")
        return RelaySkill(engine, key, bot)
    from dzip_mock import MockSkill
    return MockSkill(allow_sol=True)


def serve(port: int, key: str, skill, web_sol: bool = False, host: str = "127.0.0.1") -> None:
    Handler.site = Site(key, skill, web_sol=web_sol)
    Handler.site.updater.start()
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    lib = Handler.site.lib
    mode = "목업 데이터" if lib.mock else f"세대 {lib.generation.get('id')}"
    print(f"될집 서버 http://{host}:{port}  ({mode}, 엔진 {type(skill).__name__}, 웹 AI {'켜짐' if web_sol else '꺼짐'})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main() -> int:
    ap = argparse.ArgumentParser(description="될집 사이트·관리자·스킬 서버")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--web-sol", action="store_true", help="웹 채팅에서도 AI 답변 제공")
    ap.add_argument("--key-stdin", action="store_true", help="스킬 키를 표준입력 첫 줄에서 읽음")
    ap.add_argument("--engine", default=os.environ.get("DZIP_ENGINE_URL", ""), help="상담 엔진 주소 (예: http://127.0.0.1:18766)")
    args = ap.parse_args()
    if args.key_stdin:
        key = sys.stdin.readline().strip()
        if len(key) < 16 or not key.isascii():
            print("스킬 키는 16자 이상 ASCII여야 해요.", file=sys.stderr)
            return 1
    else:
        key = secrets.token_urlsafe(32)  # 로컬 미리보기: 아무도 모르는 임시 키로 스킬 경로를 잠금
    if args.engine and not args.key_stdin:
        print("--engine 은 엔진과 같은 스킬 키를 --key-stdin 으로 받아야 해요.", file=sys.stderr)
        return 1
    serve(args.port, key, default_skill(args.engine, key), web_sol=args.web_sol or os.environ.get("DZIP_WEB_SOL") == "1", host=args.host)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
