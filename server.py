import argparse
import contextlib
import hmac
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from corpus import active
from credentials import secret
from engine import catalog, consult, intent, searcher
from profile import FIELDS, extract
from followups import GROUPS, MONEY, SCOPED, consume, merge, question_field, short_reply
from settings import HERE, KST, RUNTIME, now

def clock():
    fixed=os.environ.get("DZIP_TEST_TIME")
    return datetime.fromisoformat(fixed).astimezone(KST) if fixed else now()

def encoded(obj):
    return json.dumps(obj,ensure_ascii=False,allow_nan=False).encode("utf8")

def match(a,b):
    return bool(a and b and isinstance(a,str) and isinstance(b,str) and hmac.compare_digest(a.encode(),b.encode()))

def question(value):
    if not isinstance(value,str) or not 1<=len(value.strip())<=1000:
        raise ValueError("질문을 1~1,000자로 입력해 주세요.")
    return value.strip()

def safe_profile(obj):
    from profile import BOOL_FIELDS, INTAKE_OPTIONS, REGIONS
    from decision import APPLICANT,RESIDENCY
    if not isinstance(obj,dict): raise ValueError("조건 형식 오류")
    options={"marriage":["미혼","기혼","사별","이혼"],"home":["무주택","주택 보유"],
             "student":["재학","해당 없음"],"region":["전국",*REGIONS],"residence":REGIONS,"job":["미취업","취업"],
             "applicantKind":APPLICANT,"registryResidencePeriod":RESIDENCY,"priorityGroup":GROUPS,**INTAKE_OPTIONS}
    bounds={"age":119,"family":30,"income":9999999,"registryAgeAtNotice":119,"registryAgeAtContract":119,
            "rank":3,"assessmentFamilySize":30,"combinedCount":30,**dict.fromkeys(MONEY,10**14)}
    p={}
    for k,v in obj.items():
        if k=="deferredFields":
            if not isinstance(v,list) or len(v)>len(FIELDS) or any(not isinstance(field,str) or field not in FIELDS for field in v):
                raise ValueError("미확인 조건 형식 오류")
            p[k]=list(dict.fromkeys(v))
        elif k in options and isinstance(v,str) and v in options[k]: p[k]=v
        elif (k=="rankUnknown" or k in BOOL_FIELDS) and type(v) is bool: p[k]=v
        elif k in bounds and type(v) is int and (1 if k in ("family","rank","assessmentFamilySize","combinedCount") else 0)<=v<=bounds[k]:
            p[k]=v
        elif k in FIELDS: raise ValueError("조건 범위를 확인해 주세요.")
    return p

class Handler(BaseHTTPRequestHandler):
    server_version="Dzip"
    def log_message(self,*args):
        pass  # Do not persist URLs, identities or conversations.

    def headers_for(self,status,kind,length=None):
        self.send_response(status)
        self.send_header("Content-Type",kind)
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; object-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if length is not None: self.send_header("Content-Length",str(length))

    def send(self,val,status=200,kind="application/json; charset=utf-8"):
        data=val if isinstance(val,bytes) else encoded(val)
        self.headers_for(status,kind,len(data))
        self.end_headers()
        if self.command!="HEAD": self.wfile.write(data)

    def error(self,status,msg):
        self.send({"error":msg},status)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            path=urlsplit(self.path).path
            c=active()
            if path=="/health":
                from models import available
                with self.server.sessions.jobs_lock:
                    callbacks=dict(self.server.sessions.callback_counts)
                    callback_inputs=dict(self.server.sessions.callback_inputs)
                    rejected_shape=self.server.sessions.last_rejected_shape
                self.send(dict(status="ok",generation=c.gen.name,notices=len(c.notices),
                               sol=self.server.sol_status,openai=available("openai") is None,
                               qwen=available("qwen") is None,
                               skill=bool(self.server.skill_key and self.server.bot_id),
                               skillResponses=self.server.skill_responses,callbacks=callbacks,
                               callbackInput=callback_inputs,lastRejectedCallbackShape=rejected_shape))
            elif path=="/api/catalog":
                self.send(dict(notices=[c.describe(n,clock()) for n in c.notices.values()],asOf=clock().isoformat(),
                               collected=c.collected,generation=c.gen.name))
            elif path in {"/","/app.js","/style.css"}:
                name={"/":"index.html","/app.js":"app.js","/style.css":"style.css"}[path]
                kind={"index.html":"text/html","app.js":"text/javascript","style.css":"text/css"}[name]
                self.send((HERE/"static"/name).read_bytes(),kind=kind+"; charset=utf-8")
            elif m:=re.fullmatch(r"/original/(n[0-9a-f]+)/([1-9]\d*)",path):
                self.pdf(c.original(m[1],int(m[2])))
            else: self.error(404,"찾을 수 없습니다.")
        except (KeyError,IndexError,FileNotFoundError): self.error(404,"자료가 없습니다.")
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
        except Exception: self.error(503,"검증된 자료를 읽지 못했습니다.")

    def pdf(self,file):
        size=file.stat().st_size
        start,end=0,size-1
        range_header=self.headers.get("Range")
        if range_header:
            m=re.fullmatch(r"bytes=(\d*)-(\d*)",range_header)
            if not m or not any(m.groups()): return self.error(416,"잘못된 범위")
            start=int(m[1]) if m[1] else max(0,size-int(m[2]))
            end=min(int(m[2]),size-1) if m[1] and m[2] else size-1
            if start>end: return self.error(416,"잘못된 범위")
        self.headers_for(206 if range_header else 200,"application/pdf",end-start+1)
        self.send_header("Accept-Ranges","bytes")
        self.send_header("Content-Disposition","inline")
        if range_header: self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command=="HEAD": return
        left=end-start+1
        with file.open("rb") as source:
            source.seek(start)
            while left:
                block=source.read(min(left,65536))
                if not block: break
                self.wfile.write(block)
                left-=len(block)

    def do_POST(self):
        try:
            path=urlsplit(self.path).path
            if path not in ("/api/answer","/api/search","/api/profile","/api/deep","/kakao/skill"):
                return self.error(404,"경로 오류")
            if path=="/kakao/skill" and not match(self.headers.get("X-Dzip-Skill-Key"),self.server.skill_key):
                return self.error(403,"스킬 인증 오류")
            if self.headers.get_content_type()!="application/json": return self.error(415,"JSON 요청이 필요합니다.")
            origin=self.headers.get("Origin")
            if origin and urlsplit(origin).netloc!=self.headers.get("Host"): return self.error(403,"출처 오류")
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=65536: return self.error(400,"본문은 64KiB 이하로 입력해 주세요.")
            obj=json.loads(self.rfile.read(size))
            if not isinstance(obj,dict): raise ValueError()
            if path=="/kakao/skill":
                bot=(obj.get("bot") or {}).get("id")
                if isinstance(bot,str): bot=bot.removesuffix("!")
                if not match(bot,self.server.bot_id): return self.error(403,"스킬 인증 오류")
                from dialogue import skill
                callback_ready=threading.Event()
                answer=skill(self.server.sessions,bot,obj,clock(),callback_ready=callback_ready)
                self.send(answer)
                self.wfile.flush()
                callback_ready.set()
                with self.server.metrics_lock: self.server.skill_responses+=1
                return
            q=question(obj.get("question",obj.get("query")))
            p=safe_profile(obj.get("profile",{}))
            if path=="/api/profile":
                asks_question=intent(q)!="자격" or bool(re.search(r"자격|예외|가능한가|가능할까|될까요",q))
                field=obj.get("pendingField")
                prompt=obj.get("followUp") or ""
                if field is not None and (not isinstance(field,str) or field not in FIELDS): raise ValueError()
                if not isinstance(prompt,str) or len(prompt)>300: raise ValueError()
                facts,answered=consume(field or question_field(prompt),prompt,q)
                if "추천" in q: facts.update(extract(q))
                saved={k:v for k,v in p.items() if k not in SCOPED}
                assessment={k:v for k,v in p.items() if k in SCOPED}
                merge(saved,assessment,facts)
                return self.send(dict(profile=saved,assessment=assessment,asksQuestion=asks_question,
                                      answered=answered,factsStated=bool(facts) and not asks_question,shortReply=short_reply(q)))
            if path=="/api/search":
                data=catalog(q,p,obj.get("recommend") is True,clock())
                # Keep machine-specific paths in diagnostics available only on loopback.
                if self.client_address[0]!="127.0.0.1" or any(h in self.headers for h in ("Forwarded","X-Forwarded-For","CF-Connecting-IP")):
                    data.pop("source",None)
                return self.send(data)
            nid=obj.get("id")
            if not isinstance(nid,str) or nid not in active().notices: return self.error(400,"공고를 먼저 선택해 주세요.")
            if path=="/api/deep":
                if obj.get("consent") is not True: return self.error(403,"질문별 전송 동의가 필요합니다.")
                from models import MODEL_MODES, analyze, available
                mode=obj.get("model","sol")
                if not isinstance(mode,str) or mode not in MODEL_MODES: raise ValueError()
                max_calls=obj.get("maxModelCalls",5)
                if type(max_calls) is not int or not 1<=max_calls<=5: raise ValueError()
                unavailable=available(mode)
                if unavailable: return self.error(409,unavailable)
                if not self.server.deep_slots.acquire(blocking=False):
                    return self.error(429,"다른 심층 상담을 처리하고 있습니다. 잠시 후 다시 시도해 주세요.")
                try:
                    self.headers_for(200,"application/x-ndjson; charset=utf-8")
                    self.end_headers()
                    for event in analyze(nid,q,p,clock(),mode,max_calls=max_calls):
                        if event["event"]=="result" and any(m.get("provider")=="sol" and m.get("generated") for m in event["models"]):
                            self.server.sol_status={**self.server.sol_status,"answerGenerated":True,"status":"실제 답변 생성 확인"}
                        self.wfile.write(encoded(event)+b"\n")
                        self.wfile.flush()
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
                except Exception: self.wfile.write(encoded({"event":"error","message":"심층 분석이 중단됐습니다. 표시된 원문을 확인해 주세요."})+b"\n")
                finally: self.server.deep_slots.release()
                return
            a,_=consult(nid,q,p,clock())
            self.send(a)
        except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError):
            self.error(400,"입력 형식 또는 선택 항목을 확인해 주세요.")
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
        except Exception:
            self.error(503,"조회가 지연되고 있습니다. 잠시 후 다시 시도해 주세요.")

def serve(port,host="127.0.0.1"):
    from dialogue import Sessions
    from models import preflight
    RUNTIME.mkdir(parents=True,exist_ok=True)
    app=ThreadingHTTPServer((host,port),Handler)
    app.sessions=Sessions(RUNTIME)
    app.skill_key=secret("DZIP_SKILL_KEY","Dzip/SkillKey") or secret("DZIP_KAKAO_SKILL_TOKEN","Dzip/KakaoSkill")
    app.bot_id=os.environ.get("DZIP_BOT_ID")
    app.metrics_lock=threading.Lock()
    app.deep_slots=threading.BoundedSemaphore(2)
    app.skill_responses=0
    app.sol_status={"status":"점검 중"}
    def probe(): app.sol_status=preflight()
    threading.Thread(target=probe,daemon=True).start()
    if os.environ.get("DZIP_TEST_TIME") is None:
        threading.Thread(target=searcher(active().gen).warm,daemon=True).start()
    def collect():
        while True:
            time.sleep(20)
            app.sessions.purge()
    threading.Thread(target=collect,daemon=True).start()
    print(f"http://{host}:{app.server_port}",flush=True)
    with app: app.serve_forever()

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--port",type=int,default=int(os.environ.get("DZIP_PORT","8766")))
    cli.add_argument("--host",default="127.0.0.1")
    args=cli.parse_args()
    serve(args.port,args.host)
