import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from corpus import active
from engine import catalog, consult, related, searcher, follow_up
from profile import extract, summary

TTL=900

def token():
    return secrets.token_urlsafe(14)

class Sessions:
    def __init__(self,root):
        self.db=root/"sessions.sqlite3"
        self.locks=[threading.RLock() for _ in range(97)]
        self.jobs={}
        self.jobs_lock=threading.Lock()
        self.pool=ThreadPoolExecutor(max_workers=2)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY,v BLOB NOT NULL)")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('hmac',?)",(secrets.token_bytes(32),))
            self.secret=db.execute("SELECT v FROM settings WHERE k='hmac'").fetchone()[0]
            db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY,expires REAL NOT NULL, data TEXT NOT NULL)")
        self.purge()

    def connect(self):
        return sqlite3.connect(self.db,timeout=10)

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
        with self.jobs_lock:
            if key not in self.jobs:
                future=self.pool.submit(lambda: list(analyze(s["id"],s["question"],s["profile"],clock))[-1]["models"][0])
                self.jobs[key]=(future,time.time()+TTL)
        return key

def button(label,**extra):
    return dict(action="message",label=label,messageText=label,extra=extra)

def reply(text,buttons=()):
    return {"version":"2.0","template":{"outputs":[{"simpleText":{"text":text[:1000]}}],"quickReplies":list(buttons)[:10]}}

def render(a):
    text=(a["decision"]+" · " if a.get("decision") else "")+a["text"]
    if a.get("followUp"): text+="\n\n"+a["followUp"]
    if a.get("sources"):
        # Keep the source visible even when an unusually large table row is returned.
        grouped={}
        for source in a["sources"]:
            label=source["label"]
            m=re.fullmatch(r"(.*?) (\d+)쪽",label)
            grouped.setdefault(m[1] if m else label,[])
            if m: grouped[m[1]].append(int(m[2]))
        references="\n".join("출처 · "+name+(" "+"·".join(str(i) for i in sorted(set(pages)))+"쪽" if pages else "")
                             for name,pages in grouped.items())
        text=text[:max(400,995-len(references))]+"\n\n"+references
    return text

def question_buttons(s,follow):
    if s.get("follow")!=follow or not s.get("ticket"): s["ticket"]=token()
    s["follow"]=follow
    choices=["무주택이에요","본인 명의 주택이 있어요"] if "본인 명의" in follow else (["재학 중이에요","학생이 아니에요"] if "재학" in follow else [])
    s["choices"]=choices
    return [button(label,ticket=s["ticket"]) for label in choices]

def welcome():
    return reply("어떤 집을 찾고 계세요? 나이, 사는 곳, 희망 지역을 알려주시면 공고를 찾아드릴게요.\n예) 36세 미혼, 서울에 살고 연봉 5천만 원이에요.",[button("서울 청년 매입임대")])

def menus(s,clock,q,recommend):
    p=s["profile"]
    if recommend and not p.get("region"):
        s["pending"]="region"
        return reply("어느 지역의 공고를 원하세요?",[button("어디든")])
    lookup=(str(p.get("region",""))+" "+("청년 " if 19<=p.get("age",0)<=39 else "")+"공공 임대주택 입주자 모집") if recommend else q
    data=catalog(lookup,p,recommend,clock,interactive=True)
    choices=data["results"][:3]
    s.update(menu=token(),ids=[v["id"] for v in choices],id=None,ticket=None,pending=None,job=None,follow=None,offer=None)
    if not choices: return reply("수집된 자료에서 이 조건에 맞는 공고를 찾지 못했습니다. 지역이나 주택 유형을 바꿔 보세요.",[button("다른 공고 찾기")])
    nums=["1️⃣","2️⃣","3️⃣"]
    return reply("\n\n".join(f"{nums[i]} {n['title']}\n{n['status']} · {n['region']}" for i,n in enumerate(choices)),
                 [button(f"{i}번 공고",choiceMenu=s["menu"]) for i in range(1,len(choices)+1)])

def select(s,index,clock):
    c=active()
    n=c.notices[s["ids"][index-1]]
    s.update(id=n["id"],menu=None,ticket=None,last=None,job=None,follow=None,offer=None)
    for key in ("question","evidence"):
        s.pop(key,None)
    p=s["profile"]
    card=c.describe(n,clock)
    a,_=consult(n["id"],"청약 신청 접수 일정과 방법",p,clock,interactive=True)
    try:
        hits,_=searcher(c.gen).query(n["id"],"입주자격 무주택 신청 자격 청년 소득 자산","bm25",.65)
        pages=[c.page(n["id"],name) for name in list(dict.fromkeys(h["file"] for h in hits))[:4]]
    except (TimeoutError, subprocess.TimeoutExpired, subprocess.CalledProcessError):
        pages=[c.page(n["id"],name) for name,meta in c.bundle(n["id"])[0].items() if not meta["empty"]]
    matched=related(pages,"입주자격 무주택자인 미혼 소득 자산",limit=1)
    basis=(matched[0][1].text[:195]+"\n출처 · "+matched[0][0].label) if matched else "자격 요건 추가 확인이 필요합니다."
    text=f"{index}번 공고를 선택하셨어요.\n{n['title']}\n\n📅 {card['status']} · {a['text'][:200]}"
    if a["sources"]: text+="\n출처 · "+a["sources"][0]["label"]
    if p: text+="\n\n내 조건 · "+summary(p)
    ask=follow_up(p)
    text+="\n\n확인필요 · "+basis+"\n\n"+ask
    if original:=s.pop("original",None):
        res,_=consult(n["id"],original,p,clock,interactive=True)
        text= text.split("\n\n확인필요")[0]+"\n\n"+render(res)
        ask=res.get("followUp") or ""
    return reply(text,question_buttons(s,ask) if ask else [])

def skill(store,bot,obj,clock):
    u=obj["userRequest"]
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
        if q=="처음부터":
            store.reset(uid)
            return welcome()
        s=store.get(uid)
        answer=respond(store,uid,s,q,extra,clock)
        store.save(uid,s)
        return answer

def respond(store,uid,s,q,extra,clock):
    p=s["profile"]
    choice=re.fullmatch(r"([1-3])번\s*공고",q)
    if "choiceMenu" in extra:
        if not choice or not s.get("menu") or extra["choiceMenu"]!=s["menu"]: return reply("이전 목록입니다. 현재 공고 선택을 유지합니다.",[button("다른 공고 찾기")])
    if "ticket" in extra:
        if extra["ticket"] and extra["ticket"]==s.get("last"): return reply("이미 반영한 선택입니다.\n내 조건 · "+summary(p))
        if not s.get("ticket") or extra["ticket"]!=s["ticket"] or q not in s.get("choices",[]):
            return reply("이전 상담의 버튼입니다. 현재 조건을 유지합니다.",[button("다른 공고 찾기")])
        s["last"],s["ticket"]=s["ticket"],None
        s.update(job=None,offer=None)
    if choice and s.get("ids") and s.get("menu") and int(choice[1])<=len(s["ids"]):
        return select(s,int(choice[1]),clock)
    if choice: return reply("목록을 다시 선택해 주세요.",[button("다른 공고 찾기")])
    if q in ("안녕","시작","도움말","웰컴","안녕하세요"): return welcome()
    if q=="다른 공고 찾기":
        for k in ("id","job","last","ticket","menu","original"): s.pop(k,None)
        if p: return menus(s,clock,"추천",True)
        return reply("찾으실 지역이나 공고 이름을 입력해 주세요.",[button("서울 청년 매입임대")])
    if q in ("AI 답변 받기","원문 근거 보기","분석 상태 확인") or "deep" in extra:
        if not s.get("id") or not s.get("offer") or extra.get("deep")!=s["offer"]: return reply("심층 상담을 다시 선택해 주세요.")
        from models import available
        if q=="원문 근거 보기":
            a,_=consult(s["id"],s["question"],p,clock,interactive=True)
            return reply(render(a))
        if reason:=available("sol"): return reply(reason)
        if not s.get("job"):
            if q=="분석 상태 확인": return reply("진행 중인 분석이 없습니다.")
            s["job"]=token()
            store.start(uid,dict(s,profile=p.copy()),clock)
        key=(uid,s["id"],s["gen"],s["job"])
        with store.jobs_lock: job=store.jobs.get(key)
        if not job: return reply("분석이 만료되었습니다. 자세히를 다시 요청해 주세요.")
        if job[0].done():
            try: result=job[0].result()
            except Exception: result={"status":"모델 연결 실패"}
            return reply(render(result) if result.get("text") else result["status"]+" · 앞서 확인한 원문을 참고해 주세요.")
        return reply("심층 답변을 작성 중입니다.\n"+s.get("evidence",""),[button("분석 상태 확인",deep=s["offer"])])
    if q in ("자세히","심층 분석","자세히 보기") and s.get("id"):
        s.update(offer=token(),job=None)
        s.setdefault("question","이 공고의 신청 자격과 예외를 확인해 주세요.")
        return reply("Sol high로 공고 발췌, 질문의 상담 주제와 필요한 조건을 전송합니다. 원하시는 방법을 선택해 주세요.",
                    [button(v,deep=s["offer"]) for v in ("AI 답변 받기","원문 근거 보기")])
    info=extract(q)
    p.update(info)
    if s.get("pending")=="region" or "추천" in q or (info and not s.get("id")):
        return menus(s,clock,q,True)
    if not s.get("id"):
        from engine import intent
        kind=intent(q)
        if kind!="자격": s["original"]=q
        return menus(s,clock,q,False)
    if info and ("ticket" in extra or q in ("무주택이에요","본인 명의 주택이 있어요","재학 중이에요","학생이 아니에요")):
        ask=follow_up(p)
        return reply("조건을 반영했습니다. "+summary(p)+"\n\n"+ask,question_buttons(s,ask))
    a,_=consult(s["id"],q,p,clock,interactive=True)
    from models import public_question
    s.update(question=public_question(q),evidence=("출처 · "+a["sources"][0]["label"] if a["sources"] else ""),job=None,offer=None,ticket=None)
    return reply(render(a),question_buttons(s,a["followUp"]) if a.get("followUp") else [button("자세히"),button("다른 공고 찾기")])
