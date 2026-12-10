import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager

import kakao_callback
from corpus import active
from engine import catalog, consult, eligibility_brief, intent
from followups import (CHOICES, MONEY, SCOPED, UNKNOWN, car_scope_mismatch, consume, corrected_monthly_income,
                       merge, money_clarification, money_scope_mismatch, normalized, question_field, short_reply)
from profile import FIELDS, new_profile_facts, summary

TTL=900
OLD_MODEL_CHOICES = {"OpenAI로 받기", "Qwen으로 받기", "두 모델 비교"}
AI_ACTIONS = {"AI 답변 받기", "원문 근거 보기", "분석 상태 확인", *OLD_MODEL_CHOICES}
PROVIDERS = {"openai": "OpenAI", "qwen": "Qwen", "sol": "Sol"}

def token():
    return secrets.token_urlsafe(14)

class Sessions:
    def __init__(self,root):
        self.db=root/"sessions.sqlite3"
        self.locks=[threading.RLock() for _ in range(97)]
        self.jobs={}
        self.jobs_lock=threading.Lock()
        self.pool=ThreadPoolExecutor(max_workers=2)
        self.callback_counts={"accepted":0,"delivered":0,"failed":0,"superseded":0}
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY,v BLOB NOT NULL)")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('hmac',?)",(secrets.token_bytes(32),))
            self.secret=db.execute("SELECT v FROM settings WHERE k='hmac'").fetchone()[0]
            db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY,expires REAL NOT NULL, data TEXT NOT NULL)")
        self.purge()

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db,timeout=10)) as db, db:
            yield db

    def purge(self):
        t=time.time()
        with self.connect() as db: db.execute("DELETE FROM sessions WHERE expires<=?",(t,))
        with self.jobs_lock:
            for key in list(self.jobs):
                if self.jobs[key][1]<=t:
                    self.jobs.pop(key)[0].cancel()

    def uid(self,bot,user):
        return hmac.new(self.secret,json.dumps([bot,user],ensure_ascii=False).encode(),"sha256").hexdigest()

    def lock(self,uid): return self.locks[int(uid[:4],16)%len(self.locks)]

    def get(self,uid):
        with self.connect() as db:
            row=db.execute("SELECT data FROM sessions WHERE id=? AND expires>?",(uid,time.time())).fetchone()
        if row:
            s=json.loads(row[0])
            if s.get("gen")==active().gen.name and (not s.get("id") or s["id"] in active().notices): return s
        return {"gen":active().gen.name,"profile":{}}

    def save(self,uid,s):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?)",(uid,time.time()+TTL,json.dumps(s,ensure_ascii=False)))

    def reset(self,uid):
        with self.connect() as db: db.execute("DELETE FROM sessions WHERE id=?",(uid,))

    def start(self,uid,s,clock):
        from models import analyze
        key=(uid,s["id"],s["gen"],s["job"])
        def generate():
            for event in analyze(s["id"], s["question"], s["profile"], clock,
                                 mode=s["jobMode"], max_calls=s["maxModelCalls"]):
                if event["event"] == "result":
                    return event["models"]
            return []
        with self.jobs_lock:
            if key not in self.jobs:
                future=self.pool.submit(generate)
                self.jobs[key]=(future,time.time()+TTL)
        return key

    def count_callback(self, outcome):
        with self.jobs_lock:
            self.callback_counts[outcome] += 1

    def register_callback(self, key, url, ready, deadline):
        with self.jobs_lock:
            future = self.jobs[key][0]
        def when_done(_future):
            # A fast result can finish before the HTTP handler has flushed its acknowledgement.
            threading.Thread(target=self.deliver, args=(key, url, ready, deadline), daemon=True).start()
        future.add_done_callback(when_done)

    def deliver(self, key, url, ready, deadline):
        uid, notice, generation, job = key
        acknowledged = ready.wait(max(0, min(5, deadline - time.monotonic())))
        with self.lock(uid):
            current = self.get(uid)
            if (current.get("id"),current.get("gen"),current.get("job"),current.get("callbackState")) != (notice,generation,job,"pending"):
                self.count_callback("superseded")
                return
            sent = False
            try:
                if acknowledged and time.monotonic() < deadline:
                    sent = kakao_callback.send_callback(url, model_status(self, uid, current), deadline)
            finally:
                current["callbackState"] = "delivered" if sent else "failed"
                self.count_callback(current["callbackState"])
                self.save(uid,current)

def button(label,**extra):
    return dict(action="message",label=label,messageText=label,extra=extra)

def reply(text,buttons=()):
    parts = [text] if isinstance(text,str) else list(text)
    buttons = list(buttons)[:10]
    ai = next((b for b in buttons if b.get("extra",{}).get("aiMenu") or
               b.get("label")=="AI 답변 받기" and b.get("extra",{}).get("provider")=="qwen"),None)
    if ai and len(parts)<3 and not any("Qwen에" in line for line in parts):
        if ai["extra"].get("aiMenu") and not ai["extra"].get("confirm"):
            note = "AI 답변 받기를 누르면 분석할 공고를 고를 수 있어요. 공고 분석을 선택하면"
        elif ai["extra"].get("aiMenu"):
            note = "아래에서 원하는 공고의 분석 버튼을 누르면"
        else:
            note = "AI 답변 받기를 누르면"
        parts.append("🤖 "+note+" 공고문 발췌, 질문 주제와 입력한 신청 조건을 Qwen에 보내 맞춤 안내를 받아요.")
    outputs = [{"simpleText":{"text":line[:1000]}} for line in parts[:3] if line]
    return {"version":"2.0","template":{"outputs":outputs,"quickReplies":buttons}}

def citations(sources,title=""):
    grouped={}
    for source in sources:
        label=source["label"].removeprefix(title+" ") if title else source["label"]
        m=re.fullmatch(r"(.*?) (\d+)쪽",label)
        pages=grouped.setdefault(m[1] if m else label,[])
        if m: pages.append(int(m[2]))
    return "\n".join("📄 출처 · "+name+(" "+"·".join(map(str,sorted(set(pages))))+"쪽" if pages else "")
                     for name,pages in grouped.items())

def render(a,title="",limit=1000):
    body=a["text"]
    if a.get("decision") in ("가능","불가"): body=a["decision"]+" · "+body
    follow = a.get("followUp")
    footer="\n\n".join(filter(None,(citations(a.get("sources",[]),title),"💬 "+follow if follow else None)))
    if not footer: return body[:limit]
    budget=max(0,limit-2-len(footer))
    if len(body)>budget: body=body[:max(0,budget-1)].rstrip()+"…"
    return (body+"\n\n"+footer)[:limit]

def question_buttons(s,answer):
    follow=answer.get("followUp")
    field=answer.get("nextField") or question_field(follow)
    choices=answer.get("choices") or CHOICES.get(field,())
    labels=list(choices) if follow else []
    s.update(follow=follow,pendingField=field if follow else None,
             choices=labels,ticket=token() if labels else None)
    return current_buttons(s)

def current_buttons(s):
    buttons=[button(label,ticket=s["ticket"]) for label in s.get("choices",[]) if s.get("ticket")]
    if not s.get("follow") and s.get("assessment",{}).get("deferredFields"):
        buttons.append(button("미확인 항목 다시 보기"))
    if s.get("offerProvider") == "qwen" and s.get("offer") and s.get("providerTicket"):
        buttons.append(qwen_button(s))
    return buttons+[button("자세히"),button("다른 공고 찾기"),button("새 상담 시작")]

def remember(s,question,answer,brief=False,source_title=""):
    from models import public_question
    if answer.get("assessmentRank") in (1,2,3):
        merge(s["profile"],s.setdefault("assessment",{}),{"rank":answer["assessmentRank"]})
    # Keep only the current button's verified local answer within the session TTL.
    # Re-running a privacy-minimized model topic can land on a different PDF page.
    evidence=render({**answer,"followUp":None},source_title)
    s.update(question=public_question(question),brief=brief,
             evidence=evidence[:1000],evidenceFor=s["id"])
    renew_qwen_offer(s)
    return question_buttons(s,answer)

def saved_profile(s):
    return {**s["profile"],**s.get("assessment",{})}


def advice_cards(advice, title):
    def bullets(lines):
        return "\n\n".join("• "+line.strip() for line in lines if isinstance(line,str) and line.strip())
    analysis = "🏠 "+advice.get("notice",title)+"\n\n🔎 내 조건으로 살펴본 결과\n"+bullets(advice["analysis"])
    actions = "📌 지금 할 일\n"+"\n\n".join(
        f"{i}. {line}" for i,line in enumerate(advice["actions"],1))
    if advice.get("followUp"):
        actions += "\n\n💬 "+advice["followUp"]
    grouped = {}
    for source in advice["evidence"]:
        label = source.get("label","").removeprefix(title+" ")
        excerpt = " ".join(source.get("text","").split()).strip("•· ")
        if label and excerpt and label not in grouped:
            grouped[label] = excerpt
    proof = []
    for label,excerpt in grouped.items():
        if len(excerpt)>83:
            excerpt=excerpt[:80].rsplit(" ",1)[0]+"…"
        proof.append(label+" · "+excerpt)
    evidence = "📄 공고문 근거\n"+bullets(proof[:6])
    return [analysis,actions,evidence]


def model_status(store, uid, s):
    back = [button("원문 근거 보기", deep=s["offer"]), button("자세히")]
    if not s.get("job"):
        return reply("아직 요청한 AI 답변이 없어요.", back)
    with store.jobs_lock:
        job = store.jobs.get((uid, s["id"], s["gen"], s["job"]))
    if not job:
        return reply("이 분석의 조회 시간이 지났어요. ‘자세히’에서 새로 요청할 수 있어요.", back)
    if not job[0].done():
        if s.get("callbackState")=="pending":
            return reply("🔎 Qwen이 입력하신 조건과 공고문을 대조하고 있어요. 이 채팅으로 결과를 보내드릴게요.", [back[0]])
        return reply("공고문을 읽고 답변과 출처를 확인하고 있어요. 잠시 뒤 ‘분석 상태 확인’을 눌러 주세요.",
                     [button("분석 상태 확인", deep=s["offer"]), back[0]])
    try:
        results = job[0].result()
    except Exception:
        results = []
    title = active().notices[s["id"]]["title"]
    sections = []
    for result in results:
        provider = PROVIDERS.get(result.get("provider"), "AI")
        advice=result.get("advice")
        if advice and advice.get("analysis") and advice.get("actions") and advice.get("evidence"):
            cards=advice_cards(advice,title)
            if result.get("adviceMode")=="verified-topic-evidence":
                cards[0]="🏠 "+title+"\n\n🔎 Qwen이 찾은 답변\n"+render({**result,"followUp":None},title,650)
            elif result.get("adviceMode")=="verified-quote-with-local-guidance":
                cards[0]+="\n\nQwen이 인용한 원문과 입력하신 조건을 대조한 결과예요."
            return reply(cards,back)
        if result.get("text"):
            model = result.get("model")
            detail = f" · {model}" if model and model.casefold() != provider.casefold() else ""
            sections.append(f"{provider}{detail}\n" + render(result, title, 435 if len(results) > 1 else 910))
        else:
            reason = result.get("status", "답변을 받지 못했어요.")
            error = re.fullmatch(r".* API HTTP (\d{3})", reason)
            if error:
                reason = {"401": "API 키 인증에 실패했어요.", "403": "모델 접근 권한을 확인해야 해요.",
                          "404": "설정한 모델을 찾을 수 없어요.", "429": "API 사용량 또는 요청 한도에 도달했어요."}.get(
                              error[1], "모델 서비스가 요청을 처리하지 못했어요.")
                reason += f" (HTTP {error[1]})"
            sections.append(provider + " · " + reason)
    if not any(result.get("text") for result in results):
        sections = (sections or ["AI 연결에 실패했어요."]) + ["공고문에서 확인한 내용\n" + s.get("evidence", "")]
    return reply("\n\n".join(sections), back)


def renew_qwen_offer(s):
    s.update(offer=token(), providerTicket=token(), offerProvider="qwen", job=None, jobMode=None)
    s.pop("listAnalysisIndex", None)
    s.setdefault("question", "이 공고의 신청 자격과 예외를 확인해 주세요.")


def qwen_button(s):
    return button("AI 답변 받기", deep=s["offer"], provider="qwen", confirm=s["providerTicket"])


def qwen_offer(s):
    renew_qwen_offer(s)
    return reply("‘AI 답변 받기’를 누르면 Qwen에 공고문 발췌, 질문 주제, 입력한 신청 조건(나이·소득·자산 등)을 보내 답변을 받아요. "
                 "‘원문 근거 보기’를 누르면 지금 확인한 공고문을 바로 볼 수 있어요.",
                 [qwen_button(s), button("원문 근거 보기", deep=s["offer"])])


def deep_reply(store, uid, s, q, extra, clock):
    if (q not in AI_ACTIONS or not s.get("id") or not s.get("offer")
            or extra.get("deep") != s["offer"]):
        return reply("이전 상담의 버튼이에요. 현재 공고에서 ‘자세히’를 다시 눌러 주세요.", [button("자세히")])
    original = button("원문 근거 보기", deep=s["offer"])
    if q == "원문 근거 보기":
        evidence = s.get("evidence") if s.get("evidenceFor") == s["id"] else ""
        if not evidence:
            a = (eligibility_brief(s["id"], saved_profile(s), clock) if s.get("brief") else
                 consult(s["id"], s["question"], saved_profile(s), clock, interactive=True)[0])
            evidence = render(a)
        return reply(evidence, [button("자세히"), button("다른 공고 찾기")])
    if s.get("offerProvider") != "qwen":
        return qwen_offer(s)
    if q == "분석 상태 확인":
        return model_status(store, uid, s)
    if (q != "AI 답변 받기" or not s.get("providerTicket") or extra.get("confirm") != s["providerTicket"]
            or extra.get("provider") != "qwen"):
        return reply("현재 상담에서 ‘자세히’를 눌러 Qwen 전송 안내를 다시 확인해 주세요.", [button("자세히"), original])
    if not s.get("job"):
        from models import available
        limit = extra.get("maxModelCalls", 5)
        if type(limit) is not int or not 1 <= limit <= 5:
            return reply("요청 설정을 읽을 수 없어요. ‘자세히’에서 다시 요청해 주세요.", [button("자세히"), original])
        if reason := available("qwen"):
            return reply(reason + "\n\n공고문에서 확인한 내용\n" + s.get("evidence", ""),
                         [original, button("자세히")])
        s.update(job=token(), jobMode="qwen", maxModelCalls=limit, callbackState=None)
        store.start(uid, dict(s, profile=saved_profile(s)), clock)
    return model_status(store, uid, s)

def condition_lines(text):
    return {hashlib.sha256(line.encode()).hexdigest()[:20]:line for line in text.splitlines() if line.strip()}


def clarify_amount(s, field, amounts):
    won, ten_thousand_won = amounts
    choices = (f"{won:,}만 원", f"{won:,}원", "모르겠어요")
    renew_qwen_offer(s)
    buttons = question_buttons(s, {"nextField": field, "followUp": s["follow"], "choices": choices})
    return reply(f"{FIELDS[field]}으로 입력하신 ‘{won:,}’의 단위를 확인할게요.\n\n"
                 f"{choices[0]}({ten_thousand_won:,}원)인가요, {choices[1]}인가요?", buttons)


def eligibility_reply(s,clock,facts):
    a=eligibility_brief(s["id"],saved_profile(s),clock)
    lines=condition_lines(a["text"])
    previous=set(s.get("shownConditions",()))
    update=[line for key,line in lines.items() if key not in previous] if a.get("followUp") else list(lines.values())
    s["shownConditions"]=list(lines)
    if facts.get("rankUnknown"):
        update.insert(0,"지금 순위를 정하실 필요는 없어요. 알려주신 조건으로 해당할 수 있는 순위를 함께 확인해 볼게요.")
    elif facts.get("priorityGroup")=="모름":
        if not any("미확인" in line or "아직" in line or "보류" in line for line in update):
            update.insert(0,"1순위 우선 자격은 미확인으로 두고, 지금 아는 조건부터 살펴볼게요.")
    elif facts.get("deferredFields"):
        if a.get("followUp") and not update:
            name=FIELDS.get(facts["deferredFields"][0],"이 항목")
            update.append(f"{name}은 나중에 확인해도 돼요.")
    elif "family" in facts:
        update.insert(0,f"가구원 수를 {facts['family']}명으로 반영했어요.")
    elif facts.get("combinedCarOwned") is False or facts.get("ownCarOwned") is False:
        scope = "본인과 심사 대상 부모 모두" if "combinedCarOwned" in facts else "본인은"
        update.insert(0, f"{scope} 차량이 없는 것으로 반영했어요.")
    elif any(k in MONEY for k in facts):
        confirmed = [f"{FIELDS[k]} {value:,}원" for k, value in facts.items() if k in MONEY]
        update.insert(0,"반영한 금액 · " + " / ".join(confirmed))
    elif any(k.startswith("assessment") for k in facts):
        update.insert(0,"반영한 조건 · "+summary(facts))
    elif not update and facts:
        known=summary(facts)
        if known: update.append(f"말씀하신 조건 · {known}")
    title=active().notices[s["id"]]["title"]
    lines = ("📋 확인한 조건\n" if len(update)>1 else "") + "\n".join(
        ("• " if len(update)>1 else "🔎 ")+line for line in update)
    follow=a.get("followUp")
    text="\n\n".join(filter(None,(lines,"💬 "+follow if follow else None,citations(a["sources"],title))))
    rank=s.get("assessment",{}).get("rank")
    topic=(f"{rank}순위 " if rank else "")+"신청 자격을 확인해 주세요."
    return reply(text,remember(s,topic,a,brief=True,source_title=active().notices[s["id"]]["title"]))

def welcome():
    return reply("안녕하세요, 될집이에요. 희망 지역과 만 나이를 ‘37세 서울’처럼 적어 주세요. 공고명을 바로 보내셔도 돼요.\n\n공고를 고르면 접수 일정과 신청 자격을 원문과 함께 확인해 드릴게요.")

def menus(s,clock,q,recommend,lead=""):
    p=s["profile"]
    if recommend and not p.get("region"):
        s["pending"]="region"
        return reply(lead+"어느 지역의 공고를 원하세요?",[button("어디든")])
    lookup=(str(p.get("region",""))+" "+("청년 " if 19<=p.get("age",0)<=39 else "")+"공공 임대주택 입주자 모집") if recommend else q
    data=catalog(lookup,p,recommend,clock,interactive=True)
    choices=data["results"][:3]
    s.update(menu=token(),ids=[v["id"] for v in choices],id=None,ticket=None,last=None,lastChoice=None,pending=None,job=None,
             follow=None,pendingField=None,assessment={},shownConditions=[],offer=None)
    s.pop("listAnalysisTickets", None)
    if not choices: return reply(lead+"수집된 자료에서 이 조건에 맞는 공고를 찾지 못했습니다. 지역이나 주택 유형을 바꿔 보세요.",[button("다른 공고 찾기")])
    nums=["1️⃣","2️⃣","3️⃣"]
    return reply(lead+"\n\n".join(f"{nums[i]} {n['title']}\n{n['status']} · {n['region']}" for i,n in enumerate(choices)),
                 [button(f"{i}번 공고",choiceMenu=s["menu"]) for i in range(1,len(choices)+1)]
                 + [button("AI 답변 받기", aiMenu=s["menu"])])


def list_ai_reply(store, uid, s, q, extra, clock):
    menu = extra.get("aiMenu")
    index_match = re.fullmatch(r"([1-3])번 공고 분석", q)
    stale = "이전 목록의 버튼이에요. 현재 목록에서 공고를 다시 선택해 주세요."
    if not menu:
        return reply(stale, [button("다른 공고 찾기")])
    if q == "AI 답변 받기" and menu == s.get("menu") and s.get("ids"):
        if not s.get("listAnalysisTickets"):
            s["listAnalysisTickets"] = [token() for _ in s["ids"]]
        rows = [button(f"{i}번 공고 분석", aiMenu=menu, deep=menu, provider="qwen", confirm=ticket)
                for i, ticket in enumerate(s["listAnalysisTickets"], 1)]
        titles = [f"{i}번 · {active().notices[nid]['title']}" for i, nid in enumerate(s["ids"], 1)]
        return reply("어느 공고를 분석할까요?\n\n" + "\n".join(titles), rows)
    if not index_match or extra.get("provider") != "qwen" or extra.get("deep") != menu or not extra.get("confirm"):
        return reply(stale, [button("다른 공고 찾기")])
    index = int(index_match[1])
    tickets = s.get("listAnalysisTickets", [])
    if menu == s.get("menu") and index <= len(tickets) and extra["confirm"] == tickets[index-1]:
        select(s, index, clock)
        s.update(offer=menu, providerTicket=extra["confirm"], listAnalysisIndex=index)
    if (menu == s.get("offer") and s.get("listAnalysisIndex") == index
            and extra["confirm"] == s.get("providerTicket")):
        return deep_reply(store, uid, s, "AI 답변 받기", extra, clock)
    return reply(stale, [button("다른 공고 찾기")])

def select(s,index,clock):
    c=active()
    n=c.notices[s["ids"][index-1]]
    s.update(id=n["id"],menu=None,ticket=None,last=None,lastChoice=None,job=None,follow=None,pendingField=None,
             assessment=s.pop("prefill",{}),offer=None)
    for key in ("question","evidence","listAnalysisTickets"):
        s.pop(key,None)
    p=s["profile"]
    card=c.describe(n,clock)
    a,_=consult(n["id"],"청약 신청 접수 일정과 방법",p,clock,interactive=True)
    rows=[r.strip() for r in a["text"].splitlines() if " · " in r and re.search(r"\d+\s*(?:월|시)|\d+:\d+",r)]
    dates="\n".join(rows) if rows else a["text"].splitlines()[0]
    heading=f"🏠 {index}번 공고를 선택하셨어요.\n{n['title']}"
    schedule="📅 "+card["status"]+" · "+re.sub(r"[^\S\n]+"," ",dates)
    if a["sources"]: schedule+="\n"+citations(a["sources"],n["title"])
    original=s.pop("original",None)
    topic=original or "이 공고의 신청 자격과 순위 요건을 확인해 주세요."
    res=consult(n["id"],original,saved_profile(s),clock,interactive=True)[0] if original else eligibility_brief(n["id"],saved_profile(s),clock)
    sections=[heading,schedule]
    if p: sections.append("📋 내 조건 · "+summary(p))
    sections.append(render(res,n["title"]))
    s["shownConditions"]=list(condition_lines(res["text"])) if not original else []
    return reply("\n\n".join(sections),remember(s,topic,res,brief=not original,source_title=n["title"]))

def skill(store,bot,obj,clock,callback_ready=None):
    u=obj["userRequest"]
    deadline=time.monotonic()+kakao_callback.CALLBACK_TTL
    user=u["user"]["id"]
    if not isinstance(user,str) or not 1<=len(user)<=512: raise ValueError()
    raw=u.get("utterance")
    if not isinstance(raw,str) or not 1<=len(raw.strip())<=1000: raise ValueError()
    q=raw.strip().removesuffix("!").strip()
    if not q: raise ValueError()
    extra=(obj.get("action") or {}).get("clientExtra") or {}
    if not isinstance(extra,dict): raise ValueError()
    uid=store.uid(bot,user)
    with store.lock(uid):
        if q in ("처음부터", "새 상담", "새 상담 시작", "상담 시작", "다시 시작", "시작", "처음으로", "안녕", "안녕하세요"):
            store.reset(uid)
            return welcome()
        s=store.get(uid)
        previous_job=s.get("job")
        answer=respond(store,uid,s,q,extra,clock)
        new_job=s.get("job") and s["job"]!=previous_job
        if new_job:
            s.pop("callbackState",None)
        if new_job and callback_ready is not None and kakao_callback.valid_callback_url(u.get("callbackUrl")):
            key=(uid,s["id"],s["gen"],s["job"])
            with store.jobs_lock:
                completed=store.jobs[key][0].done()
            if completed:
                answer=model_status(store,uid,s)
            else:
                s["callbackState"]="pending"
                store.save(uid,s)
                store.count_callback("accepted")
                store.register_callback(key,u["callbackUrl"],callback_ready,deadline)
                return {"version":"2.0","useCallback":True,"data":{"text":"🔎 입력하신 조건과 공고를 대조하고 있어요. 결과가 준비되면 이 채팅으로 보내드릴게요."}}
        store.save(uid,s)
        return answer

def respond(store,uid,s,q,extra,clock):
    p=s["profile"]
    if "aiMenu" in extra or re.fullmatch(r"[1-3]번 공고 분석", q):
        return list_ai_reply(store, uid, s, q, extra, clock)
    choice=re.fullmatch(r"([1-3])번\s*공고",q)
    if "choiceMenu" in extra:
        if not choice or not s.get("menu") or extra["choiceMenu"]!=s["menu"]: return reply("이전 목록입니다. 현재 공고 선택을 유지합니다.",[button("다른 공고 찾기")])
    if "ticket" in extra:
        if (s.get("id") and extra["ticket"] and extra["ticket"]==s.get("last")
                and (s.get("lastChoice") is None or s["lastChoice"]==q)):
            return reply("이미 반영한 선택입니다."+("\n\n"+s["follow"] if s.get("follow") else ""),current_buttons(s))
        if not s.get("ticket") or extra["ticket"]!=s["ticket"] or q not in s.get("choices",[]):
            return reply("이전 상담의 버튼입니다. 현재 조건을 유지합니다.",[button("다른 공고 찾기")])
        s["last"],s["lastChoice"],s["ticket"]=s["ticket"],q,None
        s.update(job=None,offer=None)
    if choice and s.get("ids") and s.get("menu") and int(choice[1])<=len(s["ids"]):
        return select(s,int(choice[1]),clock)
    if choice: return reply("목록을 다시 선택해 주세요.",[button("다른 공고 찾기")])
    if q in ("도움말","웰컴","사용 방법"): return welcome()
    if q=="다른 공고 찾기":
        for k in ("id","job","last","lastChoice","ticket","menu","original","assessment","prefill","follow","pendingField","offer"): s.pop(k,None)
        if p: return menus(s,clock,"추천",True)
        return reply("찾으실 지역이나 공고 이름을 입력해 주세요.",[button("서울 청년 매입임대")])
    if q in AI_ACTIONS or "deep" in extra:
        return deep_reply(store, uid, s, q, extra, clock)
    if q in ("자세히","심층 분석","자세히 보기") and s.get("id"):
        if s.get("job"):
            with store.jobs_lock:
                job = store.jobs.get((uid, s["id"], s["gen"], s["job"]))
            if job and not job[0].done():
                return model_status(store, uid, s)
        return qwen_offer(s)
    if q in ("미확인 항목 다시 보기","자격 상담 계속","자격 확인 계속") and s.get("id"):
        data=s.setdefault("assessment",{})
        if q=="미확인 항목 다시 보기":
            data.pop("deferredFields",None)
            if data.get("priorityGroup")=="모름": data.pop("priorityGroup",None)
        return eligibility_reply(s,clock,{})
    field=s.get("pendingField") or question_field(s.get("follow"))
    # A short answer to a completed or stale question cannot overwrite a known fact.
    if field and not s.get("pendingField") and field in saved_profile(s) and "ticket" not in extra:
        field=None
    intro = new_profile_facts(q, field or s.get("pending"))
    if intro and not any(key in extra for key in ("ticket", "choiceMenu", "deep")):
        # Kakao reuses the same user ID after a room is closed. A fresh introduction
        # must not inherit the prior notice, eligibility answers or model consent.
        s.clear()
        s.update(gen=active().gen.name, profile=intro)
        return menus(s, clock, q, True, "안녕하세요, 될집이에요. 새 상담을 시작할게요.\n"+summary(intro)+"\n\n")
    if s.get("id") and not extra.get("ticket"):
        correction = corrected_monthly_income(field, q, s.get("assessment", {}))
        if correction:
            merge(p, s.setdefault("assessment", {}), correction)
            return eligibility_reply(s, clock, correction)
    if s.get("id") and car_scope_mismatch(field, q, s.get("follow") or ""):
        scope = "본인과 심사 대상 부모 모두" if ("부모" in s["follow"] or field.startswith("combined")) else "본인"
        return reply(f"이번에는 {scope}의 차량 보유 여부를 확인해요.\n\n" + s["follow"], current_buttons(s))
    if s.get("id") and field in MONEY:
        if money_scope_mismatch(field, q, s.get("follow") or ""):
            combined = field.startswith("combined") or (field.startswith("assessment") and "부모" in s["follow"])
            scope = "본인과 심사 대상 부모의 합산 금액" if combined else "본인의 금액"
            return reply(f"이번 항목은 {scope}을 확인해요.\n\n" + s["follow"], current_buttons(s))
        if amounts := money_clarification(field, q):
            return clarify_amount(s, field, amounts)
    info,answered=consume(field,s.get("follow") or "",q)
    if "추천" in q:
        # A recommendation can itself carry an explicit age or location.
        from profile import extract
        info.update(extract(q))
    assessment=s.setdefault("assessment",{})
    merge(p,assessment,info)
    if not s.get("id") and info:
        prefill=s.setdefault("prefill",{})
        merge({},prefill,{k:v for k,v in info.items() if k in SCOPED and k not in ("rank","rankUnknown","deferredFields")})
    if s.get("pending")=="region" or "추천" in q or (info and not s.get("id")):
        return menus(s,clock,q,True)
    if not s.get("id"):
        if short_reply(q): return reply("먼저 원하시는 지역이나 공고명을 알려주세요.",[button("서울 청년 매입임대")])
        kind=intent(q)
        if kind!="자격": s["original"]=q
        return menus(s,clock,q,False)
    if answered or (info and intent(q)=="자격" and not re.search("자격|조건|기준|서류|접수|재계약|가능|예외",q)):
        if s.get("ticket"): s["last"],s["lastChoice"]=s["ticket"],q
        return eligibility_reply(s,clock,info)
    if short_reply(q):
        if field and normalized(q) in UNKNOWN:
            return reply("그 항목은 미확인으로 두겠습니다. 원하시면 공고문 근거를 보거나 다른 조건을 질문해 주세요.",
                         [button("자세히"),button("다른 공고 찾기")])
        if field:
            a={"nextField":field,"followUp":s["follow"],"choices":s.get("choices")}
            return reply("입력하신 값으로는 이 항목을 확인하기 어려워요.\n"+s["follow"],question_buttons(s,a))
        return reply("어떤 조건을 말씀하신 건가요? 예를 들어 ‘가구원은 2명이에요’처럼 항목을 함께 적어주세요.",
                     [button("자세히"),button("다른 공고 찾기")])
    a,_=consult(s["id"],q,saved_profile(s),clock,interactive=True)
    s["shownConditions"]=[]
    buttons=remember(s,q,a)
    if not a.get("followUp") and (p or assessment):
        buttons.insert(0,button("자격 상담 계속"))
    return reply(render(a),buttons)
