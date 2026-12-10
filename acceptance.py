"""Reproducible acceptance runs against disposable localhost HTTP servers. No paid calls."""
import argparse
import hashlib
import json
import os
import re
import secrets
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from corpus import active
from models import validate
from settings import HERE, KIT, SDK, RUNTIME, read, sha

AT="2026-12-08T12:00:00+09:00"
SEOUL="nb641ad68c354"
HANAM="n0679e4e1d74f"
Q="청약 접수 시작과 마감 시각, 신청 방법은?"
REPORT={"asOf":AT,"cases":[],"timing":{},"retrieval":{}}
def check(value,message):
    if not value: raise AssertionError(message)
def hits(name,ok):
    REPORT["retrieval"][name]=bool(ok)
    check(ok,name)
def case(i,query,expected,fn):
    try:
        actual,source=fn()
        row=dict(id=i,input=query,expected=expected,actual=actual,source=source,passed=True)
    except Exception as e:
        row=dict(id=i,input=query,expected=expected,actual=f"{type(e).__name__} · {e}",source="",passed=False)
    REPORT["cases"].append(row)
    print(i,"PASS" if row["passed"] else "FAIL",str(row["actual"])[:140],flush=True)

class Client:
    def __init__(self,root):
        self.root=root
        self.key=secrets.token_urlsafe(30)
        self.bot="acceptance-bot"
        self.proc=None
        self.start()

    def start(self):
        env=os.environ.copy()
        for k in ("OPENAI_API_KEY","CODEX_API_KEY","QWEN_API_KEY","DZIP_DATA_GO_KR_KEY","DZIP_LAW_OC"):
            env.pop(k,None)
        env.update(DZIP_TEST_TIME=AT,DZIP_STATE=str(self.root),DZIP_SKILL_KEY=self.key,DZIP_BOT_ID=self.bot,
                   DZIP_DISABLE_VAULT="1",DZIP_ENABLE_SOL="1",HF_HUB_OFFLINE="1")
        self.proc=subprocess.Popen([sys.executable,"-B","-X","utf8",str(HERE/"acceptance.py"),"--offline-server"],
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,encoding="utf8",env=env)
        self.url=self.proc.stdout.readline().strip()
        check(self.url.startswith("http://127.0.0.1:"),"테스트 서버를 시작하지 못했습니다")

    def close(self):
        if self.proc:
            self.proc.terminate()
            self.proc.wait(timeout=10)
            self.proc.stdout.close()

    def call(self,path,body=None,headers=None):
        data=json.dumps(body).encode() if body is not None else None
        request=urllib.request.Request(self.url+path,data=data,headers={"Content-Type":"application/json",**(headers or {})})
        with urllib.request.urlopen(request,timeout=120) as response:
            kind=response.headers.get_content_type()
            if kind=="application/json": return json.load(response)
            if kind=="application/x-ndjson": return [json.loads(l) for l in response if l.strip()]
            return response.read()

    def answer(self,nid,q,p=None):
        return self.call("/api/answer",dict(id=nid,question=q,profile=p or {}))
    def chat(self,q,user="demo",extra=None,key=None,bot=None):
        return self.call("/kakao/skill",{"bot":{"id":bot or self.bot},"userRequest":{"user":{"id":user},"utterance":q},
                         "action":{"clientExtra":extra or {}}},{"X-Dzip-Skill-Key":key or self.key})
    def click(self,b,user="demo"):
        return self.chat(b["messageText"],user,b["extra"])
def msg(r): return r["template"]["outputs"][0]["simpleText"]["text"]
def buttons(r): return r["template"]["quickReplies"]
def src(a): return " / ".join(s["label"] for s in a["sources"])
def bench(key,func,extract):
    series=[]
    for i in range(4):
        start=time.perf_counter()
        val=func()
        total=round((time.perf_counter()-start)*1000,1)
        ms,method=extract(val)
        series.append({"searchMs":ms,"firstEvidenceMs":total,"arrivalMs":total,"method":method})
    REPORT["timing"][key]={"first":series[0],"repeatMedian":{k:round(statistics.median(r[k] for r in series[1:]),1)
                                  for k in ("searchMs","firstEvidenceMs","arrivalMs")},"raw":series}
    return val

def main(report_dir=RUNTIME/"reports"):
    t=tempfile.TemporaryDirectory(prefix="dzip-accept-",ignore_cleanup_errors=True)
    root=Path(t.name)
    client=Client(root)
    c=active()
    shared=Path.home()/".autorag/config.json"
    before=sha(shared) if shared.exists() else None
    def test1():
        outputs=[]
        for command,cwd in (([sys.executable,"-B","-X","utf8","prepare.py"],KIT),(["node",str(KIT/"tools/verify-sdk.mjs")],SDK.parents[2])):
            proc=subprocess.run(command,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=240)
            out=proc.stdout.decode("utf-8","replace")
            check(proc.returncode==0,out[-350:])
            outputs.append(out)
        check("[4/4] PASS" in outputs[0] and "minsync-hybrid" in outputs[1],"검사 결과")
        r=bench("자연어 공고 검색",lambda:client.call("/api/search",dict(query="서울에서 청년이 신청할 수 있는 매입임대 공고를 찾아주세요")),
                lambda a:(sum(x["ms"] for x in a["diagnostics"]),a["diagnostics"][-1]["methods"]))
        path=Path(r["source"])
        hits("01 자연어 목록 1위",r["results"][0]["id"]==SEOUL and path.is_relative_to(c.gen) and path.is_file())
        check("minsync-hybrid" in r["diagnostics"][-1]["methods"],"앱 하이브리드 진단 누락")
        REPORT["kitChecks"]=[v.splitlines() for v in outputs]
        return "파일·벡터·SDK 검사 통과. 앱 자연어 1위 및 읽을 수 있는 catalog 출처",str(path)
    def test2():
        result=client.call("/api/search",dict(query="서울 청년 매입임대"))
        check(result["results"][0]["id"]==SEOUL,"제목 조회")
        a=bench("선택 공고 청약 일정",lambda:client.answer(SEOUL,Q),lambda a:(a["searchMs"],a["diagnostics"][0]["methods"]))
        s=a["sources"][0]
        hits("02 청약 5쪽",s["page"]==5 and s["attachment"]==1)
        check(all(x in a["text"] for x in ("12월 14일","10시","12월 16일","16시","인터넷","앱","LH청약플러스")),"청약 시각 또는 방법")
        check("서류제출 (온라인)" not in a["text"] and not a["decision"] and a["modelCalls"]==0,"단계 혼선")
        doc=client.call(s["url"].split("#")[0])
        check(doc.startswith(b"%PDF") and hashlib.sha256(doc).hexdigest()==c.notices[SEOUL]["files"][0]["sha256"] and s["url"].endswith("#page=5"),"PDF 무결성")
        return a["text"],s["url"]
    def test3():
        a=client.answer(SEOUL,"온라인 서류제출은 언제예요?")
        hits("03 서류제출 5쪽",a["sources"][0]["page"]==5)
        check(all(x in a["text"] for x in ("12월 21일","10시","12월 23일","16시","온라인")) and "12월 14일" not in a["text"],"서류제출 행")
        return a["text"],src(a)
    def test4():
        a=bench("선택 공고 3순위 소득",lambda:client.answer(SEOUL,"3순위는 누구 소득을 봐요?"),lambda a:(a["searchMs"],a["diagnostics"][0]["methods"]))
        hits("04 소득표 3쪽",a["sources"][0]["page"]==3)
        check(all(x in a["text"] for x in ("본인의 월평균소득","4,576,036원","이하")) and "부모" not in a["text"] and a["decision"]=="확인필요","순위별 소득 구분")
        return a["text"]+" · "+a["decision"],src(a)
    def test5():
        n=client.call("/api/search",dict(query="하남풍산3단지 국민임대"))["results"][0]
        a=client.answer(n["id"],"접수 일정과 후순위 조건은?")
        hits("05 후순위 12쪽",n["id"]==HANAM and a["sources"][0]["page"]==12)
        check(all(x in a["text"] for x in ("1순위","2,3순위","12월 15일","12월 16일","초과","후순위","17:00","게시"))
              and a["text"].count("10시")>=2 and a["text"].count("16시")>=2,"순위별 접수와 각주")
        return a["text"],src(a)
    flow={}
    def test6():
        r=client.chat("36세 미혼 서울 거주 연봉 5000, 지역 관계없이 추천")
        menu=[item for item in buttons(r) if "choiceMenu" in item.get("extra",{})]
        check(1<=len(menu)<=3 and "1️⃣" in msg(r) and menu[0]["label"]==menu[0]["messageText"]=="1번 공고","추천 목록 형식")
        check(len(buttons(r))==len(menu) and all("Qwen" not in card["simpleText"]["text"] for card in r["template"]["outputs"]),"목록은 공고 선택만 안내")
        s=client.click(menu[0])
        selected=msg(s)
        check(all(v in selected for v in ("1번 공고",c.notices[SEOUL]["title"],"36세","미혼","거주지 서울","희망 지역 전국","5,000","접수")),"선택 공고와 입력 조건")
        pages=(c.page(SEOUL,k) for k,v in c.bundle(SEOUL)[0].items() if v["page"]==3)
        basis=next(page for page in pages if page.attachment==1)
        source_label=basis.label.removeprefix(c.notices[SEOUL]["title"]+" ")
        check(any("출처" in line and source_label in line for line in selected.splitlines()) and "무주택" in selected,
              "무주택 자격 조건과 선택 공고의 3쪽 출처")
        questions=[line for line in selected.splitlines() if "?" in line]
        check(selected.count("?")==1 and re.search(r"(본인|신청자).*(주택|집)|(무주택)",questions[0]),"미확인 주택 상태에 대한 질문 하나")
        flow.update(btn=buttons(s)[0],sel=msg(s),menu=menu)
        return msg(s),"카카오 로컬 웹훅, 실제 목록·선택 버튼"
    def test7():
        r=client.chat("47세 미혼, 서울에서 추천해 주세요","age47")
        check("청년" not in msg(r) and "기숙사" not in msg(r),"일반 추천에 청년 후보")
        a=client.answer(SEOUL,"47세 미혼도 청년 공고에서 대학생이나 다른 별도 자격으로 신청할 수 있나요?",{"age":47,"marriage":"미혼"})
        hits("07 별도 자격 근거",any(s["page"]==3 for s in a["sources"]))
        check("재학" in a["text"] and "취업준비" in a["text"] and a["decision"]=="확인필요" and a["followUp"].count("?")==1,"별도 경로")
        return msg(r)+" / "+a["text"],src(a)
    def test8():
        b=flow["btn"]; check(b["messageText"]=="무주택이에요" and b["extra"]["ticket"],"실제 버튼")
        client.close();client.start()
        s=client.click(b)
        dup=client.click(b)
        check("무주택" in msg(s) and "이미 반영" in msg(dup),"복원 또는 중복 클릭")
        return msg(s)+" / "+msg(dup),"재시작한 별도 HTTP 프로세스와 SQLite"
    def test9():
        old=flow["btn"]
        m=client.chat("다른 공고 찾기")
        check(len(buttons(m))>=2,"다른 공고 후보 필요")
        cur=client.click(buttons(m)[1])
        stale=client.click(old)
        check("2번 공고" in msg(cur) and "이전" in msg(stale),"오래된 티켓 처리")
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(client.chat,"접수 일정은?","demo")
            b=pool.submit(client.chat,"처음부터","new")
            one,two=msg(a.result()),msg(b.result())
        check("출처" in one and "출처" not in two and c.notices[SEOUL]["title"] not in one,"사용자·선택 범위")
        with sqlite3.connect(root/"sessions.sqlite3") as db:
            secret=db.execute("select v from settings where k='hmac'").fetchone()[0]
            import hmac
            uid=hmac.new(secret,json.dumps([client.bot,"demo"],ensure_ascii=False).encode(),"sha256").hexdigest()
            check("무주택" in db.execute("select data from sessions where id=?",(uid,)).fetchone()[0] or
                  json.loads(db.execute("select data from sessions where id=?",(uid,)).fetchone()[0])["profile"]["home"]=="무주택","주택 상태 유지")
            db.execute("update sessions set expires=? where id=?",(time.time()-1,uid))
        expired=client.click(old)
        replay=client.click(flow["menu"][0])
        check("이전" in msg(expired) and "이전" in msg(replay),"만료 후 이전 버튼")
        return "공고 변경 후 옛 버튼 거절, 두 사용자 동시 응답 격리, TTL 경과 상태 및 이전 목록 거절","로컬 웹훅 · 서버의 만료 시각 주입"
    def test10():
        parts=[]
        for nid,version,basis in (("n34f81fee5328","l20260819","2026-08-19"),("nf9309cc9f940","l20250305","2025-03-05")):
            a=client.answer(nid,"기준 법령과 시행판은?")
            hits("10 "+version,a["law"]["version"]==version and a["law"]["basis"]==basis and a["sources"] and
                 all("law.go.kr" in s["url"] for s in a["sources"]))
            labels=[s["label"] for s in a["sources"]]
            cited_by=a["law"].get("noticeSources",[])
            if version=="l20260819":
                check(len(labels)==2 and any("[별표 5] 행복주택" in s and "제2호가목" in s for s in labels)
                      and any("시행규칙 제17조" in s and "제1항·제2항" in s for s in labels),"행복주택 별표와 관련 조문")
                check(any(s["page"]==25 for s in cited_by),"행복주택 별표를 직접 인용한 공고문 쪽")
            else:
                needed={"제4조":"제1항·제3항","제27조":"제5항","제53조":"제10호"}
                check(len(labels)==len(needed) and all(any(s.startswith("주택공급에 관한 규칙 "+art+" ·") and part in s
                                                       for s in labels) for art,part in needed.items()),"선착순 공급의 조·항·호")
                check(all(s["page"]==5 for s in cited_by) and cited_by,"선착순 공급의 원문 5쪽")
                absent=client.answer(nid,"기준 법령 제4조제999항은?")
                check(not absent["sources"] and "확인" in absent["text"],"직접 확인되지 않은 항은 확인필요")
            parts.append(a["text"])
        nid="nb07ae00c378e"
        checked={}
        for name in c.bundle(nid)[0]:
            p=c.page(nid,name)
            if p.page==1: checked[p.attachment]=p
        check(set(checked)=={1,2} and checked[1].source!=checked[2].source,"두 첨부 매핑")
        for i,p in checked.items():
            data=client.call(p.url.split("#")[0]); check(hashlib.sha256(data).hexdigest()==c.notices[nid]["files"][i-1]["sha256"],"실제 첨부 불일치")
            parts.append(p.label)
        return "\n".join(parts),"periods.json · 해당 시행판 조문/별표 · 고흥도양 첨부 1·2 PDF"
    def test11():
        p=next(c.page(SEOUL,k) for k,v in c.bundle(SEOUL)[0].items() if v["page"]==3)
        rows=[r for r in p.records if r.cells and r.cells[0] in ("2순위","3순위") and "4,576,036" in r.text]
        entries={r.key:(r.text,p) for r in rows}
        r2=next(r for r in rows if r.cells[0]=="2순위")
        r3=next(r for r in rows if r.cells[0]=="3순위")
        errors=[]
        for txt,ref,decision in ((r3.text,"fake","확인필요"),(r2.text,r2.key,"확인필요"),(r3.text,r3.key,"불가"),(r3.text.replace("4,576,036","6,452,897"),r3.key,"확인필요")):
            try: validate({"action":"answer","decision":decision,"claims":[dict(text=txt,refs=[ref])],"followUp":"무주택이신가요?"},entries,"3순위",{})
            except ValueError as e: errors.append(str(e))
        check(len(errors)==4,"미검출 인용 오류")
        from models import execute
        class Invalid:
            status={"model":"모의","effort":"high"};usage=None
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def turn(self,_): return '{"action":"answer","decision":"가능","claims":[{"text":"가능합니다","refs":["fake"]}]}'
        with patch("models.Sol",Invalid):
            fallback=execute("sol",entries,{},c,SEOUL,"laws","3순위",{})
        check(fallback["calls"]==2 and fallback["decision"]=="확인필요" and "text" not in fallback,"한 번 수정 후 안전 전환")
        return " / ".join(errors)+" · 수정 1회 후 확인필요",p.label
    def test12():
        h=client.call("/health")
        check(h["status"]=="ok" and not h["qwen"] and h["sol"].get("session")==False,"무키 상태")
        a=client.answer(SEOUL,Q)
        check(a["modelCalls"]==0 and a["sources"][0]["page"]==5,"오프라인 일정")
        events=client.call("/api/deep",dict(id=SEOUL,question="신청 자격은?",consent=True))
        check(events[0]["event"]=="evidence" and events[0]["answer"]["sources"] and
              events[-1]["models"][0]["status"]!="검증 완료","연결 실패 시 근거 보존")
        codes=[]
        for kwargs in ({"key":"invalid"},{"bot":"wrong"}):
            try: client.chat("안녕하세요",**kwargs)
            except urllib.error.HTTPError as e: codes.append(e.code)
        check(codes==[403,403],"스킬 인증 불일치")
        for req,expected in ((urllib.request.Request(client.url+"/kakao/skill",data=b"x",headers={"X-Dzip-Skill-Key":client.key}),415),
                             (urllib.request.Request(client.url+"/kakao/skill",data=b"{",headers={"X-Dzip-Skill-Key":client.key,"Content-Type":"application/json"}),400)):
            try: urllib.request.urlopen(req)
            except urllib.error.HTTPError as e: check(e.code==expected,"콘텐츠 형식");continue
            raise AssertionError("잘못된 입력 허용")
        return "키 0개·외부 연결 실패 모의. 원문 우선 수신, 외부 모델 실패, 스킬 403/403·415·400","격리 서버 /health, /api/deep NDJSON, /kakao/skill"
    cases=[
        ("키트와 자연어 검색","두 검사 PASS, 현재 경로와 minsync-hybrid",test1),
        ("서울 청년 매입임대 → 접수 시간·신청처","12월 14일 10시~16일 16시, 인터넷·앱, PDF 5쪽",test2),
        ("온라인 서류제출은 언제예요?","12월 21일 10시~23일 16시, PDF 5쪽",test3),
        ("3순위는 누구 소득을 봐요?","본인 4,576,036원 이하, 3쪽, 전체 자격 보류",test4),
        ("하남풍산3단지 접수·후순위","1순위 15일, 2·3순위 16일 10~16시, 중단과 17시 공지",test5),
        ("36세 미혼 서울 거주 연봉 5000, 지역 관계없이 추천 → 1번","전국, 연봉·거주 유지, 선택 요약, 질문 하나",test6),
        ("47세 미혼 서울 추천 → 특정 청년 공고의 별도 자격","일반 추천 청년 추정 없음. 재학·취업준비 경로",test7),
        ("실제 버튼 → 재시작 → 클릭 → 중복 클릭","유효 티켓 복원 및 1회 적용",test8),
        ("공고 변경 → 옛 버튼, 다른 사용자 동시 질문, 만료","새 공고와 프로필 보전, 만료 후 재선택",test9),
        ("정정공고 2건과 고흥도양 첨부 2개","원 공고일의 서로 다른 판, 두 파일의 물리 1쪽",test10),
        ("가짜 줄·다른 순위·금액·예외 누락 주입","거절 및 한 번 수정 후 확인필요",test11),
        ("키 없는 서버 및 외부 단절·인증 오류","로컬 성공, 근거 보존, 부적절한 스킬 요청 거절",test12)]
    try:
        for i,(q,e,fn) in enumerate(cases,1): case(i,q,e,fn)
    finally:
        client.close();t.cleanup()
    REPORT["commonConfig"]={"before":before,"after":sha(shared) if shared.exists() else None}
    REPORT["runAt"]=datetime.now().astimezone().isoformat()
    report_dir.mkdir(parents=True,exist_ok=True)
    (report_dir/"acceptance.json").write_text(json.dumps(REPORT,ensure_ascii=False,indent=2),encoding="utf8")
    return int(not all(row["passed"] for row in REPORT["cases"]))

if __name__=="__main__":
    if "--offline-server" in sys.argv:
        # Isolated negative test, never modifies host network or authentication.
        from server import serve
        def offline(*args): raise ConnectionError("simulated network disconnect")
        with patch("models.Sol.__enter__",offline):
            serve(0)
    else:
        parser=argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--report-dir",type=Path,default=RUNTIME/"reports",help="Directory for acceptance.json")
        raise SystemExit(main(parser.parse_args().report_dir))
