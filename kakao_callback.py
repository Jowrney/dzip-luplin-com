"""Single-attempt delivery to the Kakao OpenBuilder callback for the current skill."""
import json
import re
import time
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit


CALLBACK_TTL = 300
CALLBACK_HOST = "bot-api.kakao.com"
_SEGMENT = r"[A-Za-z0-9_-]+"
_TOKEN = r"[A-Za-z0-9_~.=-]+"
_CALLBACK_PATH = re.compile(rf"(?:/v1/bots/{_SEGMENT}/callbacks?(?:/{_TOKEN})?|/callback/{_TOKEN})")
# These names classify authenticated inputs only; valid_callback_url controls delivery.
_KAKAO_SUFFIXES = ("kakao.com", "kakaoi.ai", "kakaocdn.net")
_SERVICE_WORDS = frozenset(("bot", "bots", "api", "talk", "kapi", "cb", "callback", "chatbot", "skill",
                            "skills", "kakaoi", "i", "openbuilder", "builder", "channel", "prod", "dev", "test"))
_ROUTE_WORDS = frozenset(("api", "v1", "v2", "v3", "bot", "bots", "callback", "callbacks", "skill",
                          "skills", "channel", "channels", "chatbot", "openbuilder", "kakaoi"))


def callback_shape(value):
    """Return bounded public vocabulary for counters. Never return any opaque URL component."""
    if value is None or value == "":
        return {"status": "missing"}
    if valid_callback_url(value):
        return {"status": "valid"}
    if not isinstance(value, str) or not value.isascii() or len(value) > 8192:
        return {"status": "other"}
    try:
        target = urlsplit(value)
        host = target.hostname or ""
    except ValueError:
        return {"status": "other"}
    if target.scheme != "https" or target.username is not None or target.password is not None:
        return {"status": "other"}
    suffix = next((s for s in _KAKAO_SUFFIXES if host == s or host.endswith("." + s)), None)
    if not suffix:
        return {"status": "other"}
    labels = host[:-len(suffix)].rstrip(".").split(".") if host != suffix else []
    def service_label(label):
        words = label.split("-")
        return len(words) <= 3 and all(word in _SERVICE_WORDS for word in words)
    public_host = host if len(labels) <= 3 and all(service_label(label) for label in labels) else "*." + suffix
    parts = target.path.strip("/").split("/") if target.path.strip("/") else []
    shape = []
    past_callback = False
    opaque_next = False
    for segment in parts[:8]:
        public = segment if not (past_callback or opaque_next) and segment in _ROUTE_WORDS else "*"
        shape.append(public)
        past_callback |= public in ("callback", "callbacks")
        opaque_next = public in ("bots", "channels", "skills")
    if len(parts) > 8:
        shape.append("…")
    return {"status": "kakao-rejected", "host": public_host, "path": "/" + "/".join(shape),
            "hasQuery": bool(target.query)}


def valid_callback_url(value):
    if not isinstance(value, str) or not value.isascii() or not 1 <= len(value) <= 8192:
        return False
    if any(ord(c) < 33 or ord(c) == 127 or c in "\\#" for c in value):
        return False
    try:
        target = urlsplit(value)
    except ValueError:
        return False
    if target.scheme != "https" or target.netloc.lower() not in (CALLBACK_HOST, CALLBACK_HOST + ":443"):
        return False
    if not _CALLBACK_PATH.fullmatch(target.path):
        return False
    if target.query and not re.fullmatch(r"[A-Za-z0-9_~.=&%+/-]+", target.query):
        return False
    token = target.path.rsplit("/", 1)[-1]
    return bool(target.query) if token in ("callback", "callbacks") else token not in (".", "..")


def send_callback(url, skill_response, deadline):
    """POST a final skill template before the monotonic deadline. Never retry or log the URL."""
    if not valid_callback_url(url) or not isinstance(skill_response, dict):
        return False
    template = skill_response.get("template")
    if skill_response.get("version") != "2.0" or not isinstance(template, dict) or not template.get("outputs"):
        return False
    remaining = deadline - time.monotonic() - 1
    if remaining <= 0:
        return False
    target = urlsplit(url)
    path = target.path + ("?" + target.query if target.query else "")
    conn = HTTPSConnection(CALLBACK_HOST, timeout=min(3.0, remaining))
    try:
        body = json.dumps({"version": "2.0", "template": template}, ensure_ascii=False).encode("utf-8")
        conn.connect()
        remaining = deadline - time.monotonic() - 1
        if remaining <= 0:
            return False
        conn.sock.settimeout(min(3.0, remaining))
        conn.request("POST", path, body=body, headers={"Content-Type": "application/json; charset=utf-8"})
        with conn.getresponse() as response:
            if not 200 <= response.status < 300:
                return False
            raw = response.read(16_385)
            if len(raw) > 16_384:
                return False
            receipt = json.loads(raw)
            return isinstance(receipt, dict) and receipt.get("status") == "SUCCESS"
    except (OSError, HTTPException, ValueError, TypeError, RecursionError):
        return False
    finally:
        conn.close()
