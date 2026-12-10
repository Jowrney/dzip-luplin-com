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
