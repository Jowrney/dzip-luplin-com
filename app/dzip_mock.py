"""목업 대화 엔진 — 서버 쪽 `dzip_kakao.Skill`이 준비되기 전까지 화면을 돌리는 용도.

실제 Skill과 같은 인터페이스를 따릅니다.

    turn(user, utterance, extra) -> 카카오 스킬 응답 dict (§7.2)
    sessions()                   -> 관리자 '현재 대화' 목록용 요약
    session(user)                -> 한 대화의 선택 공고·질문·답변

답변 문구는 운영 캡처(img/site-06~10)와 같게 맞췄고, 판정 카드는
[서울지역본부] 26년 4차 청년 매입임대 3쪽의 3순위 기준만 압니다.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field

from dzip_library import Library

AI = "AI 답변 받기"
EVIDENCE = "원문 근거 보기"
POLL = "답변 확인"
RESET = "다른 공고 찾기"
SCHEDULE = "📅 접수 일정"
DOCUMENTS = "📄 필요 서류"

TTL = 15 * 60
AI_DELAY = 6.0  # 목업 AI 답변이 준비되기까지 걸리는 시간(초)

YOUTH_ID = "n7a1e5c0b9d24"
DORM_ID = "n2f6b8d3e1a07"
IKSAN_ID = "nc9b23c1ccc7e"
HANAM_ID = "n0679e4e1d74f"

YOUTH = {
    "rank": 3,
    "age": (19, 39),
    "income": 4_576_036,  # 원/월
    "assets": 25_100,  # 만원
    "car": 4_542,  # 만원
    "period": "2026년 12월 14일 ~ 12월 16일",
    "source": "[서울지역본부] 26년 4차 청년 매입임대주택 공고문 3쪽",
}

WELCOME = (
    "🏠 안녕하세요, 될집이에요. 어느 지역에서 집을 찾고 계세요?\n\n"
    "희망 지역과 나이를 알려주시면 살펴볼 만한 공고를 찾아드릴게요. "
    "이미 봐 두신 공고가 있다면 ‘익산한스빌 접수는 언제예요?’처럼 바로 물어보셔도 돼요."
)

REGIONS = {
    "서울": "서울특별시", "경기": "경기도", "부천": "경기도", "하남": "경기도", "의정부": "경기도",
    "강원": "강원특별자치도", "동해": "강원특별자치도", "전북": "전북특별자치도", "익산": "전북특별자치도",
    "군산": "전북특별자치도", "경북": "경상북도", "포항": "경상북도", "구미": "경상북도",
    "경남": "경상남도", "남해": "경상남도", "울산": "울산광역시", "전남": "전남광주통합특별시",
    "광주": "전남광주통합특별시", "고흥": "전남광주통합특별시",
}

NUMS = "1️⃣ 2️⃣ 3️⃣".split()


@dataclass
class Chat:
    choices: list = field(default_factory=list)
    selected: str | None = None
    question: str | None = None
    mode: str = "검색"
    job: dict | None = None
    replies: list = field(default_factory=list)
    touched: float = field(default_factory=time.time)
    ticket: str = ""
    profile: dict = field(default_factory=dict)
    asking: str | None = None
    model: str = "sol"


# ---------- 숫자·조건 추출 ----------

def _man(text: str) -> int | None:
    """'1억 5천만', '8천만원', '250만', '3600' → 만원 단위 정수."""
    t = text.replace(",", "").replace(" ", "")
    m = re.match(r"(?:(\d+(?:\.\d+)?)억)?(?:(\d+)천)?(?:(\d+)백)?(\d+)?(만)?", t)
    if not m or not any(m.groups()[:4]):
        return None
    eok, cheon, baek, rest, _ = m.groups()
    value = 0.0
    if eok:
        value += float(eok) * 10000
    if cheon:
        value += int(cheon) * 1000
    if baek:
        value += int(baek) * 100
    if rest:
        value += int(rest)
    return int(value)


def profile_facts(text: str, profile: dict) -> dict:
    p = dict(profile)
    if m := re.search(r"(?:만\s*)?(\d{2})\s*(?:세|살)", text):
        p["age"] = int(m.group(1))
    if "미혼" in text or "싱글" in text:
        p["married"] = False
    elif "기혼" in text or "결혼했" in text:
        p["married"] = True
    if "무주택" in text or "집 없" in text:
        p["house"] = False
    elif "주택 보유" in text or "집 있" in text or "주택보유" in text:
        p["house"] = True
    for key, region in REGIONS.items():
        if key in text:
            p["region"] = region
            p["regionWord"] = key
            break
    if re.search(r"(부모|아버지|어머니|남편|아내)\S*\s*(월급|연봉|소득)", text):
        pass  # 남의 돈은 본인 값으로 받지 않음
    elif m := re.search(r"(월급|월\s*소득|월)\s*([\d억천백만,\s]+)\s*(?:만\s*)?원?(?!\s*이하)", text):
        if (v := _man(m.group(2))) is not None:
            p["income"] = v * 12
    elif m := re.search(r"(연봉|연\s*소득)\s*([\d억천백만,\s]+)", text):
        if (v := _man(m.group(2))) is not None:
            p["income"] = v
    if re.search(r"소득\s*(?:은|이)?\s*없", text):
        p["income"] = 0
    if m := re.search(r"(?:총\s*자산|자산)\s*(?:은|이)?\s*([\d억천백만,\s]+)", text):
        if (v := _man(m.group(1))) is not None:
            p["assets"] = v
    if re.search(r"(차|자동차)\s*(?:는|가)?\s*없", text):
        p["car"] = 0
    elif m := re.search(r"(?:차|자동차)\s*(?:는|가)?\s*([\d억천백만,\s]+)", text):
        if (v := _man(m.group(1))) is not None:
            p["car"] = v
    return p


def won(man: int) -> str:
    eok, rest = divmod(int(man), 10000)
    if eok and rest:
        return f"{eok}억 {rest:,}만 원"
    if eok:
        return f"{eok}억 원"
    return f"{rest:,}만 원"


# ---------- 엔진 ----------

class MockSkill:
    def __init__(self, library: Library | None = None, allow_sol: bool = True):
        self.lib = library or Library()
        self.allow_sol = allow_sol
        self.config = None  # dzip_config.RuntimeConfig — Site가 연결
        self.mode_for = lambda user: "sol"  # 채널별 AI 모델(sol·qwen·compare·off) — Site가 연결
        self._chats: dict[str, Chat] = {}
        self._lock = threading.Lock()

    # ---- 공개 인터페이스 ----

    def turn(self, user: str, utterance: str, extra: dict | None = None) -> dict:
        with self._lock:
            self._expire()
            chat = self._chats.get(user)
            if chat is None:
                chat = self._chats[user] = Chat()
            chat.touched = time.time()
            chat.model = self.mode_for(user)
            text, buttons = self._reply(chat, utterance.strip(), extra or {})
            chat.ticket = secrets.token_hex(4)
            if text and POLL not in buttons:
                chat.replies.append(text)
                chat.replies = chat.replies[-6:]
            return self._kakao(text, buttons, chat.ticket)

    def sessions(self) -> list[dict]:
        with self._lock:
            self._expire()
            now = time.time()
            out = []
            for user, chat in self._chats.items():
                doc = self.lib.get(chat.selected) if chat.selected else None
                out.append({
                    "user": user,
                    "title": doc["title"] if doc else (chat.question if chat.question else None),
                    "busy": bool(chat.job and not chat.job.get("done")),
                    "pages": len(chat.replies) if (doc or chat.question) else 0,
                    "ageSeconds": now - chat.touched,
                })
            return sorted(out, key=lambda c: c["ageSeconds"])

    def session(self, user: str) -> dict | None:
        with self._lock:
            chat = self._chats.get(user)
            if not chat:
                return None
            doc = self.lib.get(chat.selected) if chat.selected else None
            return {
                "selected": doc["title"] if doc else None,
                "question": chat.question,
                "mode": chat.mode,
                "replies": list(chat.replies[-3:]),
            }

    # ---- 내부 ----

    def _expire(self) -> None:
        cutoff = time.time() - TTL
        for user in [u for u, c in self._chats.items() if c.touched < cutoff]:
            del self._chats[user]

    @staticmethod
    def _kakao(text: str, buttons: list[str], ticket: str) -> dict:
        template: dict = {"outputs": [{"simpleText": {"text": text}}]}
        if buttons:
            template["quickReplies"] = [
                {"label": b, "action": "message", "messageText": b, "extra": {"ticket": ticket}} for b in buttons
            ]
        return {"version": "2.0", "template": template}

    def _title(self, doc_id: str) -> str:
        doc = self.lib.get(doc_id)
        return doc["title"] if doc else ""

    def _reply(self, chat: Chat, u: str, extra: dict) -> tuple[str, list[str]]:
        plain = re.sub(r"^[^\w\[]+", "", u).strip()  # 버튼 앞 이모지 제거

        if plain in ("도움말", "웰컴", "처음부터", RESET, "시작"):
            self._reset(chat)
            return WELCOME, []

        if plain == POLL:
            return self._poll(chat)

        if plain == AI:
            return self._start_ai(chat)

        if plain == EVIDENCE:
            return self._evidence(chat)

        if m := re.fullmatch(r"(\d)\s*번(?:\s*공고)?", plain):
            stale = extra.get("ticket") and chat.ticket and extra.get("ticket") != chat.ticket
            idx = int(m.group(1)) - 1
            if stale or not (0 <= idx < len(chat.choices)):
                return "예전 목록의 버튼이에요. 지역이나 공고 이름을 다시 보내 주세요.", [RESET]
            return self._open(chat, idx)

        if plain in ("접수 일정",) and chat.selected:
            return self._schedule(chat)

        if plain in ("필요 서류",) and chat.selected:
            return self._documents(chat)

        chat.question = u
        before = chat.profile
        chat.profile = profile_facts(u, chat.profile)
        named = "익산한스빌" in u or ("익산" in u and "접수" in u) or "하남풍산" in u

        # 판정 중인 공고에 조건을 더 알려 준 경우 (다른 공고 이름을 말하면 그쪽으로)
        if chat.selected == YOUTH_ID and chat.mode == "조건 확인" and not named and chat.profile != before:
            return self._verdict(chat, first=False)

        # 공고 이름으로 묻기
        if "익산한스빌" in u or ("익산" in u and "접수" in u):
            chat.selected, chat.mode = IKSAN_ID, "즉시 안내"
            text = (
                "🗓️ 2026년 12월 22일~12월 23일, 오전 10시부터 오후 4시까지 현장에서만 접수하실 수 있어요.\n\n"
                "점심시간(낮 12시~오후 1시)에는 접수하지 않아요.\n\n"
                "출처 · 익산한스빌 국민임대주택 자격완화 공고문 10쪽"
            )
            return text, self._after_answer()
        if "하남풍산" in u:
            chat.selected, chat.mode = HANAM_ID, "즉시 안내"
            text = (
                "💰 하남풍산3단지 국민임대 임대조건이에요.\n\n"
                "[임대보증금 · 월임대료]\n"
                "• 36A (36.96㎡) · 18,520,000원 · 월 216,300원\n"
                "• 46A (46.85㎡) · 29,870,000원 · 월 302,400원\n"
                "※ 임대보증금과 월임대료는 상호전환할 수 있어요.\n\n"
                "출처 · 하남풍산3단지 국민임대 예비입주자 모집 공고문 4쪽"
            )
            return text, self._after_answer()

        # 조건으로 찾기
        region = chat.profile.get("region")
        if region:
            return self._candidates(chat)

        # 공고명 일부로 찾기
        words = [w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", u) if w not in ("공고", "주택", "모집", "언제", "얼마")]
        hits = [d for d in self.lib.list("notice") if any(w in d["title"] for w in words)][:3]
        if hits:
            chat.choices = [d["id"] for d in hits]
            lines = ["🔎 말씀하신 이름과 비슷한 공고예요. 번호를 골라 주세요.", ""]
            for i, d in enumerate(hits):
                lines += [f"{NUMS[i]} {d['title']}", ""]
            return "\n".join(lines).rstrip(), [f"{i + 1}번 공고" for i in range(len(hits))]

        return (
            "말씀하신 내용으로는 공고를 찾지 못했어요.\n\n"
            "지역과 나이를 함께 보내 주시거나(예: 27세 미혼이고 월급 250만 원, 서울에서 찾아요), "
            "공고 이름 일부를 보내 주세요."
        ), []

    def _reset(self, chat: Chat) -> None:
        chat.choices, chat.selected, chat.question = [], None, None
        chat.mode, chat.job, chat.replies, chat.profile, chat.asking = "검색", None, [], {}, None

    def _after_answer(self) -> list[str]:
        return ([AI] if self.allow_sol else []) + [RESET]

    def _candidates(self, chat: Chat) -> tuple[str, list[str]]:
        p = chat.profile
        region = p["region"]
        docs = [d for d in self.lib.list("notice") if d.get("region") == region and d.get("status") != "접수마감"]
        age = p.get("age")
        if region == "서울특별시" and (age is None or age <= 39) and not p.get("married"):
            docs = [self.lib.get(YOUTH_ID), self.lib.get(DORM_ID)]
            docs = [d for d in docs if d]
        docs = docs[:3]
        if not docs:
            return f"{p.get('regionWord', '')}에서 지금 접수 중인 공고를 찾지 못했어요. 다른 지역도 알려 주세요.", [RESET]
        chat.choices = [d["id"] for d in docs]
        chat.mode = "검색"
        lines = [f"🔎 {p.get('regionWord', '')}에서 살펴보실 만한 공고예요. 번호를 고르면 말씀하신 조건으로 신청 요건을 확인해 드릴게요.", ""]
        for i, d in enumerate(docs):
            lines += [f"{NUMS[i]} {d['title']}", ""]
        return "\n".join(lines).rstrip(), [f"{i + 1}번 공고" for i in range(len(docs))]

    def _open(self, chat: Chat, idx: int) -> tuple[str, list[str]]:
        chat.selected = chat.choices[idx]
        if chat.selected == YOUTH_ID:
            chat.mode = "조건 확인"
            return self._verdict(chat, first=True, idx=idx)
        chat.mode = "즉시 안내"
        doc = self.lib.get(chat.selected)
        text = (
            f"{NUMS[idx]}번 공고를 선택하셨어요.\n{doc['title']}\n\n"
            f"▪ 유형 · {doc.get('kind', '-')}\n▪ 지역 · {doc.get('region', '-')}\n▪ 마감 · {doc.get('deadline', '-')}\n\n"
            "접수 일정이나 필요 서류를 눌러 보시거나, 궁금한 점을 보내 주세요."
        )
        return text, [SCHEDULE, DOCUMENTS, RESET]

    def _verdict(self, chat: Chat, first: bool, idx: int = 0) -> tuple[str, list[str]]:
        p = chat.profile
        rows, unknown, bad = [], [], []
        lo, hi = YOUTH["age"]

        def row(ok, label, value):
            mark = "✅" if ok is True else "❌" if ok is False else "❔"
            rows.append(f"{mark} {label} · {value}")
            if ok is None:
                unknown.append(label)
            elif ok is False:
                bad.append(label)

        age = p.get("age")
        row(None if age is None else lo <= age <= hi, "연령",
            f"만 {age}세 (기준 {lo}~{hi}세)" if age is not None else f"만 {lo}~{hi}세여야 해요")
        married = p.get("married")
        row(None if married is None else not married, "혼인", "미혼" if married is False else "기혼" if married else "미혼이어야 해요")
        house = p.get("house")
        row(None if house is None else not house, "주택", "본인 무주택" if house is False else "주택 보유" if house else "본인이 무주택이어야 해요")
        income = p.get("income")
        limit = YOUTH["income"]
        if income is None:
            row(None, "소득", f"월 {limit:,}원 이하")
        else:
            monthly = income * 10000 / 12
            row(monthly <= limit, "소득", f"월 약 {round(monthly / 10000):,}만 원 (기준 {limit:,}원 이하)")
        assets = p.get("assets")
        row(None if assets is None else assets <= YOUTH["assets"], "총자산",
            f"{won(assets)} (기준 {won(YOUTH['assets'])} 이하)" if assets is not None else f"{won(YOUTH['assets'])} 이하")
        car = p.get("car")
        row(None if car is None else car <= YOUTH["car"], "자동차",
            "없음" if car == 0 else f"{won(car)} (기준 {won(YOUTH['car'])} 이하)" if car is not None else f"{won(YOUTH['car'])} 이하")

        head = []
        if first:
            said = []
            if age is not None:
                said.append(f"{age}세")
            if married is not None:
                said.append("기혼" if married else "미혼")
            if income is not None:
                said.append(f"연봉 {income:,}만 원")
            head = [f"{NUMS[idx]}번 공고를 선택하셨어요.", self._title(YOUTH_ID), f"🗓️ 접수 기간 · {YOUTH['period']}", ""]
            if said:
                head += ["말씀하신 조건 · " + " · ".join(said), ""]
        body = [f"🧾 {YOUTH['rank']}순위 신청 요건 (본인 기준)", ""] + rows + [""]

        buttons = [SCHEDULE, DOCUMENTS, RESET]
        if bad:
            body += [f"❌ {', '.join(bad)} 기준을 넘어서 {YOUTH['rank']}순위로는 신청이 어려워요.", ""]
            chat.asking = None
        elif unknown:
            body += [f"지금까지 알려주신 항목은 기준 안이에요. 남은 {len(unknown)}개 항목을 확인하면 결론을 말씀드릴게요.", ""]
        else:
            body += [
                f"✅ 말씀하신 내용대로라면 {YOUTH['rank']}순위로 신청할 수 있어요.",
                "실제 심사는 기관이 조회한 소득·자산으로 하므로 결과가 달라질 수 있어요.",
                "",
            ]
        body.append(f"출처 · {YOUTH['source']}")
        if unknown and not bad:
            nxt = unknown[0]
            ask = {
                "주택": ("공고일 기준 본인의 주택 보유 여부를 알려주세요.", ["무주택이에요", "주택 보유예요"]),
                "총자산": ("본인 명의 총자산(예금·부동산 등)이 얼마인지 알려주세요.", ["총자산 5천만 원", "총자산 1억 원"]),
                "자동차": ("본인 명의 자동차가 있다면 차량가액을 알려주세요.", ["차 없어요"]),
                "소득": ("본인 월 소득을 알려주세요.", []),
                "연령": ("만 나이를 알려주세요.", []),
                "혼인": ("혼인 여부를 알려주세요.", ["미혼이에요"]),
            }[nxt]
            chat.asking = nxt
            body += ["", ask[0]]
            buttons = ask[1] + [SCHEDULE, DOCUMENTS]
        return "\n".join(head + body), buttons

    def _schedule(self, chat: Chat) -> tuple[str, list[str]]:
        chat.mode = "즉시 안내"
        if chat.selected == YOUTH_ID:
            text = (
                "🗓️ 접수 일정이에요.\n\n"
                "• 신청 접수 · 2026년 12월 14일(월) ~ 12월 16일(수), LH청약플러스 인터넷 접수\n"
                "• 서류제출 대상자 발표 · 2027년 1월 6일(수)\n"
                "• 당첨자 발표 · 2027년 3월 중 (예정)\n\n"
                f"출처 · {self._title(YOUTH_ID)} 공고문 2쪽"
            )
        elif chat.selected == IKSAN_ID:
            text = (
                "🗓️ 2026년 12월 22일~12월 23일, 오전 10시부터 오후 4시까지 현장에서만 접수하실 수 있어요.\n\n"
                "점심시간(낮 12시~오후 1시)에는 접수하지 않아요.\n\n"
                "출처 · 익산한스빌 국민임대주택 자격완화 공고문 10쪽"
            )
        else:
            doc = self.lib.get(chat.selected) or {}
            text = f"🗓️ 이 공고의 접수 마감일은 {doc.get('deadline', '-')}예요.\n\n자세한 일정은 ‘{AI}’로 공고문에서 찾아 정리해 드릴게요."
        return text, self._after_answer()

    def _documents(self, chat: Chat) -> tuple[str, list[str]]:
        chat.mode = "즉시 안내"
        if chat.selected != YOUTH_ID:
            return f"📄 필요 서류는 공고문마다 달라요. ‘{AI}’를 누르면 공고문에서 찾아 정리해 드릴게요.", self._after_answer()
        pages = self.lib.pages(YOUTH_ID)
        page7 = next((p["text"] for p in pages if p["page"] == 7), "")
        body = page7.split("\n", 2)[-1] if page7 else ""
        text = f"📄 필요 서류예요.\n\n{body}\n…\n\n출처 · {self._title(YOUTH_ID)} 공고문 7쪽"
        return text, self._after_answer()

    def _evidence(self, chat: Chat) -> tuple[str, list[str]]:
        if not chat.selected:
            return "먼저 공고를 골라 주세요.", [RESET]
        pages = self.lib.pages(chat.selected)
        if not pages:
            return "이 공고는 추출한 본문이 없어요.", [RESET]
        p = pages[-1]
        snippet = p["text"][:260].rstrip() + ("…" if len(p["text"]) > 260 else "")
        return f"📖 원문 근거\n\n{snippet}\n\n출처 · {self._title(chat.selected)} {p['page']}쪽", self._after_answer()

    def _start_ai(self, chat: Chat) -> tuple[str, list[str]]:
        if not self.allow_sol or chat.model == "off":
            return "지금은 AI 답변을 쓰지 않도록 설정돼 있어요.", [RESET]
        if not chat.selected:
            return "먼저 공고를 고르거나 공고 이름을 넣어 물어봐 주세요.", [RESET]
        chat.mode = AI
        chat.job = {"ready": time.time() + AI_DELAY, "done": False, "model": chat.model, "results": None}
        if chat.model in ("qwen", "compare") and self._qwen_ready():
            job, doc_id = chat.job, chat.selected
            question = chat.question or f"{self._title(doc_id)}의 신청 자격, 접수 일정, 필요 서류를 짧게 정리해 주세요."
            job["ready"] = float("inf")
            threading.Thread(target=self._run_llm, args=(job, doc_id, question), daemon=True).start()
        pages = self.lib.pages(chat.selected)
        cited = ", ".join(f"{p['page']}쪽" for p in pages[:3]) or "1쪽"
        return (
            "🤖 공고문과 법령에서 근거를 모으고 있어요.\n\n"
            f"확인한 원문 · {self._title(chat.selected)} {cited}\n\n"
            f"잠시 뒤 ‘{POLL}’을 눌러 주세요."
        ), [POLL]

    def _poll(self, chat: Chat) -> tuple[str, list[str]]:
        job = chat.job
        if not job:
            return "확인할 답변이 없어요. 궁금한 점을 다시 보내 주세요.", [RESET]
        if time.time() < job["ready"]:
            return "아직 정리하고 있어요. 잠시 뒤 다시 눌러 주세요.", [POLL]
        job["done"] = True
        chat.job = None
        title = self._title(chat.selected)
        if job.get("results") is not None:
            return self._llm_text(job), [EVIDENCE, RESET]
        if chat.selected == IKSAN_ID:
            body = (
                "익산한스빌 국민임대주택은 2026년 12월 22일(월)부터 23일(화)까지, 오전 10시부터 오후 4시까지 "
                "익산한스빌 관리사무소에서 현장 접수만 받아요. [1]\n\n"
                "점심시간(12:00~13:00)에는 접수하지 않고, 선착순이라 공급세대가 모두 계약되면 일찍 마감될 수 있어요. [1]\n\n"
                "이번 모집은 소득·총자산 요건과 무주택 요건을 완화했어요. [2]\n\n"
                "[1] 익산한스빌 국민임대주택 자격완화 공고문 10쪽\n[2] 같은 공고문 1쪽"
            )
        else:
            body = (
                f"{title} 공고문에서 찾은 근거를 정리했어요. [1]\n\n"
                "(목업 답변) 서버의 AI 답변(Sol)이 연결되면 실제 공고문 쪽을 인용한 답변이 여기에 보여요.\n\n"
                f"[1] {title} 공고문"
            )
        if job.get("model") in ("qwen", "compare"):
            body += "\n\n(Qwen API 키와 Base URL을 관리자 › AI 모델에서 저장하면 Qwen이 실제로 답해요.)"
        return f"🤖 AI 답변\n\n{body}", [EVIDENCE, RESET]

    # ---- 실제 모델(Qwen) ----

    def _qwen_ready(self) -> bool:
        q = self.config.qwen() if self.config else {}
        return bool(q.get("baseUrl") and q.get("apiKey"))

    def _run_llm(self, job: dict, doc_id: str, question: str) -> None:
        from dzip_llm import LLMError, grounded
        cfg = self.config.get()
        results = []
        if job["model"] == "compare":
            results.append({"label": "Sol · gpt-6.2-sol", "error": "Sol은 운영 PC의 Hermes·Codex 세션에서만 호출돼요. 이 서버에서는 Qwen 답만 비교합니다."})
        try:
            out = grounded(cfg["llm"]["providers"]["qwen"], cfg["autorag"], question, self._title(doc_id), self.lib.pages(doc_id))
            results.append({"label": f"Qwen · {out['model']}", **out})
        except LLMError as e:
            results.append({"label": "Qwen", "error": str(e)})
        job["results"] = results
        job["ready"] = 0

    @staticmethod
    def _llm_text(job: dict) -> str:
        blocks = []
        for r in job["results"]:
            if r.get("error"):
                blocks.append(f"[{r['label']}]\n답을 받지 못했어요 · {r['error']}")
                continue
            meta = f"{r.get('seconds', '-')}초"
            if r.get("inputTokens") is not None:
                meta += f" · 입력 {r['inputTokens']:,} · 출력 {r.get('outputTokens') or 0:,} 토큰"
            cites = "\n".join(r.get("citations") or [])
            blocks.append(f"[{r['label']}] {meta}\n\n{r['text']}" + (f"\n\n{cites}" if cites else ""))
        return "🤖 AI 답변\n\n" + "\n\n────────\n\n".join(blocks)
