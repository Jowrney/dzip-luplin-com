"""운영 상담 엔진(server.py)의 /kakao/skill로 웹 채팅을 중계합니다.

공개 사이트의 '웹에서 써 보기'와 관리자 테스트 채팅이 카카오톡 채널과 같은 엔진·같은 답을 쓰게 합니다.
엔진은 루프백에서만 받고, 요청에는 엔진과 같은 스킬 키(X-Dzip-Skill-Key)와 봇 ID를 붙입니다.
"""

from __future__ import annotations

import http.client
import json
from urllib.parse import urlsplit


class RelaySkill:
    allow_sol = True

    def __init__(self, engine: str, key: str, bot_id: str, timeout: float = 80):
        u = urlsplit(engine)
        if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("엔진 주소는 루프백 http 주소여야 해요.")
        if not key or not bot_id:
            raise ValueError("엔진 중계에는 스킬 키와 봇 ID가 필요해요.")
        self.host, self.port = u.hostname, u.port or 80
        self.key, self.bot_id, self.timeout = key, bot_id, timeout

    def turn(self, user: str, utterance: str, extra: dict | None = None) -> dict:
        body = json.dumps({
            "bot": {"id": self.bot_id},
            "userRequest": {"user": {"id": user[:500]}, "utterance": utterance, "block": {"name": ""}},
            "action": {"clientExtra": extra or {}},
        }, ensure_ascii=False).encode("utf-8")
        conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("POST", "/kakao/skill", body, {"Content-Type": "application/json", "X-Dzip-Skill-Key": self.key})
            r = conn.getresponse()
            data = r.read()
        finally:
            conn.close()
        if r.status != 200:
            raise RuntimeError(f"엔진 응답 {r.status}")
        return json.loads(data)

    # 관리자 '현재 대화'는 엔진의 SQLite 세션에 있어 여기서는 보여 주지 않습니다.
    def sessions(self) -> list[dict]:
        return []

    def session(self, user: str) -> dict | None:
        return None
