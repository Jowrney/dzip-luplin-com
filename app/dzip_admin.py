"""관리자 콘솔 인증.

- 비밀번호는 `python -B -X utf8 dzip_admin.py --set-password`로 설정합니다(10자 이상).
  scrypt(n=2^14, r=8, p=1) 해시와 salt만 `DZIP_ADMIN_FILE`(기본 ../private/admin.json)에 저장합니다.
- 로그인하면 32바이트 랜덤 토큰을 쿠키 `dzip_admin`으로 발급하고, 서버 메모리에는 토큰의
  SHA-256만 둡니다. 12시간 유효, 최대 20개, 서버를 다시 켜면 모두 로그아웃됩니다.
- 실패 제한: 15분 동안 접속 주소별 5회, 전체 30회. 해시 계산 전에 검사합니다.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from collections import deque
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
COOKIE = "dzip_admin"
TOKEN_TTL = 12 * 3600
MAX_TOKENS = 20
FAIL_WINDOW = 15 * 60
FAIL_PER_IP = 5
FAIL_TOTAL = 30
MIN_PASSWORD = 10
SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def admin_file() -> Path:
    return Path(os.environ.get("DZIP_ADMIN_FILE") or APP_DIR.parent / "private" / "admin.json")


def _hash(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)


def set_password(password: str, path: Path | None = None) -> Path:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 해요.")
    path = path or admin_file()
    salt = secrets.token_bytes(16)
    record = {"scrypt": SCRYPT, "salt": salt.hex(), "hash": _hash(password, salt, **SCRYPT).hex()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return path


class AdminAuth:
    def __init__(self, path: Path | None = None):
        self.path = path or admin_file()
        self._tokens: dict[str, float] = {}  # sha256(token) -> 만료 시각
        self._fails: dict[str, deque] = {}
        self._all_fails: deque = deque()
        self._lock = threading.Lock()

    def configured(self) -> bool:
        return self._record() is not None

    def _record(self) -> dict | None:
        try:
            with open(self.path, encoding="utf-8") as f:
                rec = json.load(f)
            if rec.get("salt") and rec.get("hash"):
                return rec
        except (OSError, ValueError):
            pass
        return None

    def _prune(self, now: float) -> None:
        cutoff = now - FAIL_WINDOW
        while self._all_fails and self._all_fails[0] < cutoff:
            self._all_fails.popleft()
        for ip in list(self._fails):
            q = self._fails[ip]
            while q and q[0] < cutoff:
                q.popleft()
            if not q:
                del self._fails[ip]
        for digest in [d for d, exp in self._tokens.items() if exp < now]:
            del self._tokens[digest]

    def login(self, ip: str, password: str) -> tuple[str | None, int, str]:
        """(토큰, 상태 코드, 오류 문구). 성공하면 토큰과 200."""
        now = time.time()
        with self._lock:
            self._prune(now)
            if len(self._fails.get(ip, ())) >= FAIL_PER_IP or len(self._all_fails) >= FAIL_TOTAL:
                return None, 429, "로그인 시도가 너무 많아요. 15분 뒤에 다시 시도해 주세요."
        rec = self._record()
        if rec is None:
            return None, 503, "관리자 비밀번호가 아직 설정되지 않았어요. 서버에서 dzip_admin.py --set-password 를 실행해 주세요."
        params = rec.get("scrypt") or SCRYPT
        try:
            got = _hash(str(password or ""), bytes.fromhex(rec["salt"]), int(params["n"]), int(params["r"]), int(params["p"]))
            ok = hmac.compare_digest(got.hex(), rec["hash"])
        except (ValueError, KeyError):
            ok = False
        with self._lock:
            if not ok:
                self._fails.setdefault(ip, deque()).append(now)
                self._all_fails.append(now)
                return None, 401, "비밀번호가 맞지 않아요."
            token = secrets.token_urlsafe(32)
            self._tokens[hashlib.sha256(token.encode()).hexdigest()] = now + TOKEN_TTL
            while len(self._tokens) > MAX_TOKENS:
                oldest = min(self._tokens, key=self._tokens.get)
                del self._tokens[oldest]
            return token, 200, ""

    def check(self, token: str | None) -> bool:
        if not token:
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            exp = self._tokens.get(digest)
            if exp is None:
                return False
            if exp < time.time():
                del self._tokens[digest]
                return False
            return True

    def logout(self, token: str | None) -> None:
        if token:
            with self._lock:
                self._tokens.pop(hashlib.sha256(token.encode()).hexdigest(), None)


def cookie_header(token: str, secure: bool, clear: bool = False) -> str:
    parts = [f"{COOKIE}={'' if clear else token}", "Path=/api/admin", "HttpOnly", "SameSite=Strict"]
    parts.append("Max-Age=0" if clear else f"Max-Age={TOKEN_TTL}")
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description="될집 관리자 비밀번호 설정")
    ap.add_argument("--set-password", action="store_true", help="비밀번호를 새로 정합니다")
    args = ap.parse_args()
    if not args.set_password:
        ap.print_help()
        return 1
    if sys.stdin.isatty():
        pw = getpass.getpass("새 관리자 비밀번호(10자 이상): ")
        if pw != getpass.getpass("한 번 더: "):
            print("두 비밀번호가 달라요.", file=sys.stderr)
            return 1
    else:
        pw = sys.stdin.readline().rstrip("\r\n")
    try:
        path = set_password(pw)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"저장했어요: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
