import re
import subprocess
import time
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from corpus import active, digest
from eligibility import brief, rank_answer, rank_overview, youth_brief, youth_rules
from profile import eligible_candidate
from retrieval import Search
from settings import now

@lru_cache(maxsize=3)
def searcher(gen):
    return Search(gen)

def compact(value):
    return re.sub(r"\s+", "", value)

def terms(q):
    return [s for s in re.findall(r"[가-힣a-zA-Z0-9]+",q) if len(s)>1 and s not in {"공고","이","주세요","알려주세요","방법은","언제예요"}]

def catalog(query, profile=None, recommend=False, clock=None, force_hybrid=False, interactive=False):
    c,clock = active(),clock or now()
    rows = [c.describe(n,clock) for n in c.notices.values()]
    ds = searcher(c.gen)
    title_part = re.split(r"\s+(?=(?:[1-9]\s*순위|후순위|청약\s*접수|접수\s*일정|신청\s*(?:방법|자격)|온라인\s*서류|소득\s*기준))",query,maxsplit=1)[0]
    words = terms(title_part)
    title = lambda n: compact(n["title"]).lower()
    # A number in a title identifies a complex, block, round or year. Numbers
    # in the consultation (age, rank, household size or income) describe people.
    identifiers=[]
    for word in words:
        for m in re.finditer(r"([가-힣a-zA-Z-]*)(\d+)(단지|블록|차|년)?",word):
            prefix,digits,suffix=m.groups()
            if suffix or (prefix and any(re.search(re.escape(prefix)+r"\d",title(row),re.I) for row in rows)):
                identifiers.append(re.compile(r"(?<!\d)"+re.escape(prefix+digits+(suffix or ""))+r"(?!\d)",re.I))
    def compatible(n):
        return all(pattern.search(title(n)) for pattern in identifiers)
    exact = [n["id"] for n in rows if words and all(w.lower() in title(n) for w in words) and compatible(n)]
    diag = []
    hits = []
    if interactive or (len(exact)==1 and not force_hybrid):
        try:
            hits,d = ds.query("catalog",title_part,"bm25",.85 if interactive else 12)
        except (TimeoutError,subprocess.TimeoutExpired,subprocess.CalledProcessError):
            if not interactive: raise
            d=dict(methods=["verified-catalog"],fallback=True,reason="카카오 목록 조회 시간 초과")
        diag.append(d)
    if not interactive and (not hits or Path(hits[0]["file"]).stem not in exact):
        hits,d = ds.query("catalog",query)
        diag.append(d)
    ranks = list(dict.fromkeys(Path(h["file"]).stem for h in hits))
    if interactive and not ranks:
        ranks=sorted((n["id"] for n in rows if any(w in title(n) for w in words)),
                     key=lambda nid:-sum(w in compact(c.notices[nid]["title"]) for w in words))
    if recommend:
        rows = [n for n in rows if eligible_candidate(n,profile or {})]
        def recommendation(n):
            p=profile or {}
            specific = "청년" in n["title"] and 19<=p.get("age",0)<=39
            return (n["status"] not in ("접수 전","접수 중"), not specific,
                    not (p.get("residence","~") in n["region"]), n["id"] not in ranks,
                    ranks.index(n["id"]) if n["id"] in ranks else 100)
        rows.sort(key=recommendation)
    else:
        rows = [n for n in rows if n["id"] in ranks and compatible(n)]
        rows.sort(key=lambda n:(n["id"] not in exact,ranks.index(n["id"])))
    source=next((h["source"] for h in hits if rows and Path(h["file"]).stem==rows[0]["id"]),None)
    return {"results":rows[:3 if recommend else 12], "diagnostics":diag,"source":source,"generation":c.gen.name}

STAGES = {
    "발표":r"서류제출대상자발표|서류심사대상자발표",
    "당첨":r"당첨.*발표|예비.*순번발표",
    "서류":r"대상자서류제출|서류제출(기간|일|접수|방법|\(온라인)|심사서류제출|서류접수",
    "신청":r"청약신청|신청접수|접수일시|인터넷접수|신청일시|신청기간|청약접수|현장접수",
}
def intent(q):
    if re.search(r"법령|시행판|법적\s*근거|기준법|제\s*\d+\s*조(?:의\s*\d+)?|별표\s*\d+",q): return "법령"
    if re.search("서류|서면",q) and re.search("어떤|무슨|필요|준비|목록|구비|가져|증명서|공통|무엇|뭘|뭐[예에가]|제출해야",q) and not re.search("언제|며칠|기한|마감|발표|시각",q): return "서류목록"
    if re.search(r"순번\s*발표|당첨.*발표|예비자.*발표",q): return "당첨"
    if "발표" in q and "서류" in q: return "발표"
    if "서류" in q and re.search("언제|기간|일정|제출일|온라인|시각|시간|방법|장소",q): return "서류"
    if re.search("접수|마감|일정|신청처|신청.?방법|신청.?장소|청약.*언제|신청.*언제",q): return "신청"
    if re.search("소득|연봉|자산|자동차",q) and re.search(r"[1-9]\s*순위",q): return "순위"
    plain=compact(q)
    if "전환" in plain and re.search(r"이율|금리|전환율|전환률|몇[%퍼]|몇프로",plain):
        if re.search(r"보증금|임대료|월세",plain) or re.search(r"전환(?:이율|금리)",plain):
            return "전환이율"
    if (re.search(r"임대료|월세|보증금",plain) and
            not re.search(r"전환|증액|감액|인상|갱신|재계약|납부|납입|수납|결제|자동이체|계좌|고지|반환|연체",plain) and
            re.search(r"얼마|금액|시세|몇[퍼%]|(?:임대료|월세|보증금)(?:은|는)?[?!.]*$",plain)):
        return "임대금액"
    return "자격"

FACETS = {
    "서류목록":["공통 제출서류 제출대상자 필수 증명서 발급처"],
    "순위":["입주순위 소득 자산 기준 월평균소득 자산기준 자동차"],
    "자격":["입주자격 신청자격 무주택 세대구성원 혼인 나이 거주지",
          "예외 완화 별도 신청 자격 대학생 취업준비생 자격요건"],
}
def pick_pages(c,nid,q,kind,deep=False,interactive=False):
    ds=searcher(c.gen)
    simple = kind in STAGES or kind in ("서류목록","임대금액","전환이율")
    mode = "bm25" if simple or interactive else "hybrid"
    if kind in STAGES:
        add = {"신청":"모집일정 청약신청 신청접수 신청일시 신청방법 후순위", "서류":"온라인 대상자 서류제출 일정",
               "발표":"서류제출 대상자 발표 일정", "당첨":"예비자 순번 당첨자 발표 일정"}[kind]
        queries = [q+" "+add]
    elif kind=="임대금액":
        queries=[q+" 임대조건 시중 시세 임대보증금 월임대료 주택내역"]
    elif kind=="전환이율":
        queries=[q+" 임대보증금 월임대료 전환한도 증액 전환이율 실제 적용 시점"]
    else:
        queries = [q]+FACETS.get(kind,[])
        if deep:
            queries += ["입주순위 소득 자산 자동차 주택 가구원 기준", "예외 대체 자격 선정 순위", "신청 자격 확인 제출 서류"]
    queries=list(dict.fromkeys(queries))
    # A busy embedding worker must not hold a Kakao webhook in the executor queue.
    deadline=time.monotonic()+.85
    futures = [] if interactive else [ds.executor.submit(ds.query,nid,s,mode,.85 if simple else 15) for s in queries]
    diag, firsts, scores, pages = [], [], defaultdict(float), {}
    for i,query in enumerate(queries):
        try:
            hits,d = ds.query(nid,query,mode,max(.01,deadline-time.monotonic())) if interactive else futures[i].result()
        except (TimeoutError,subprocess.TimeoutExpired,subprocess.CalledProcessError,RuntimeError):
            if simple or interactive:
                hits,d=[],dict(methods=["verified-corpus"],fallback=True,reason="BM25 실패 또는 0.85초 초과")
            else:
                hits,d=ds.query(nid,q,"bm25")
                d.update(fallback=True,reason="하이브리드 실패 후 BM25")
        diag.append(d)
        seen=set()
        for hit in hits[:14]:
            p=c.page(nid,hit["file"])
            key=(p.attachment,p.page)
            if key in seen: continue
            if not seen: firsts.append(key)
            scores[key]+=1/(16+len(seen))
            seen.add(key)
            pages[key]=p
    ordered=list(dict.fromkeys(firsts+sorted(scores,key=scores.get,reverse=True)))
    if not ordered and interactive:
        keywords=terms(" ".join(queries))
        found=[c.page(nid,name) for name,meta in c.bundle(nid)[0].items() if not meta["empty"]]
        def score(page):
            return sum(any(w in r.text for r in page.records) for w in keywords)
        found.sort(key=score,reverse=True)
        return found[:4 if simple else 7],diag+[dict(methods=["verified-corpus"],fallback=True)]
    return [pages[k] for k in ordered[:4 if simple else 7]],diag

def select_stage(p,kind):
    pattern=STAGES[kind]
    rows=[]
    for line in p.records:
        cs,hs=line.cells,line.heads
        if not cs: continue
        first=compact(cs[0])
        when=r"\d\s*[./월:]\s*\d"
        if re.search(pattern,first) and len(cs)>=2 and re.search(when,cs[1]):
            if kind=="서류" and "발표" in first: continue
            rows.append((line,cs[0],cs[1],cs[2] if len(cs)>2 else ""))
        else:
            for k,(h,v) in enumerate(zip(hs,cs)):
                if not re.search(pattern,compact(h)) or not re.search(when,v): continue
                if kind=="신청" and re.search("발표|서류|방법",h): continue
                if kind=="서류" and "발표" in h and "서류제출일" not in compact(v): continue
                if kind=="서류" and "발표" in h:
                    v=re.split(r"서류\s*제출일\s*[:：]?",v)[-1].strip()
                if kind=="발표": v=re.split(r"서류\s*제출일",v)[0].strip()
                ranks=[x for head,x in zip(hs,cs) if "순위" in head or "공급유형" in head]
                how=" · ".join(dict.fromkeys(x for head,x in zip(hs,cs) if re.search("신청.*방법|접수장소|제출 장소",head)))
                rows.append((line," ".join(ranks) or h,v,how))
                break
    return rows

def date_text(value):
    value=re.sub(r"(?:(20\d{2})\s*[.]\s*)?(?<!\d)(\d{1,2})\s*\.\s*(\d{1,2})\s*\.?(?!\d)",
                 lambda m:(m[1]+"년 " if m[1] else "")+str(int(m[2]))+"월 "+str(int(m[3]))+"일",value)
    return re.sub(r"(?<!\d)(\d{1,2}):00(?!\d)",r"\1시",value).replace("~"," ~ ").strip()

def make_answer(text,pages,diag,decision=None,follow=None,**extra):
    sources={p.url:p.citation() for p in pages}
    return dict(text=text, sources=list(sources.values()), diagnostics=diag, decision=decision,
                followUp=follow, modelCalls=0, **extra)

@lru_cache(maxsize=48)
def brief_candidates(c,nid,map_digest,proof_digest):
    # Cache the search order only. Corpus.page rechecks each selected page and
    # original even when an index lookup is reused between conversation turns.
    try:
        hits,diag=searcher(c.gen).query(nid,"신청자격 입주자격 입주순위 공고일 현재 자격요건 소득기준","bm25",.65)
    except (OSError,TimeoutError,subprocess.SubprocessError,RuntimeError):
        hits,diag=[],dict(methods=["verified-corpus"],fallback=True,reason="검증한 공고 본문 조회")
    entries=c.bundle(nid)[0]
    names=list(dict.fromkeys(h["file"] for h in hits if h["file"] in entries and not entries[h["file"]]["empty"]))
    # Include introductory and eligibility sections if the index only found
    # references in application forms or the BM25 process could not respond.
    front=[f for f,item in entries.items() if not item["empty"]][:12]
    return tuple(dict.fromkeys(names[:9]+front)),diag

def brief_pages(c,nid):
    mapping=c.gen/"pages"/nid/"physical.json"
    receipt=c.gen/"receipts"/(nid+"-checksums.json")
    names,diag=brief_candidates(c,nid,digest(mapping),digest(receipt))
    return [c.page(nid,f) for f in names],[dict(diag)]

def brief_result(c,nid,profile):
    started=time.perf_counter()
    pages,diag=brief_pages(c,nid)
    result=brief(c,nid,profile,pages)
    result.update(diagnostics=diag,searchMs=round((time.perf_counter()-started)*1000,1))
    return result,pages

def eligibility_brief(nid,profile=None,clock=None):
    """Explain the next application condition from this generation's notice."""
    c=active()
    if nid not in c.notices: raise KeyError(nid)
    return brief_result(c,nid,profile or {})[0]

def stage(c,n,q,kind,pages,diag):
    def find(candidates):
        choices=[]
        for i,p in enumerate(candidates):
            rows=select_stage(p,kind)
            if rows:
                score=sum(3 for _,_,w,_ in rows if re.search(r"\d:\d\d",w))
                score+=3*any("후순위" in r.text for r in p.records) if "후순위" in q else 0
                score+=2*any(re.search(r"인터넷|모바일|현장|온라인",how) for _,_,_,how in rows)
                choices.append((score,-i,p,rows))
        return max(choices,key=lambda x:x[:2]) if choices else None
    choice=find(pages)
    if not choice or choice[0]<3:
        scanned=[c.page(n["id"],name) for name in c.bundle(n["id"])[0]]
        better=find(scanned)
        if better and (not choice or better[0]>choice[0]):
            choice=better
            diag.append(dict(methods=["verified-corpus"],fallback=True,reason="단계별 원문 표 보완"))
    if not choice:
        card=c.describe(n,now())
        if kind=="신청" and card["begin"] and card["end"]:
            return make_answer(f"기관 접수일은 {card['begin']} ~ {card['end']}입니다. 이 단계의 정확한 접수 시각과 방법은 확인이 필요합니다.",[],diag,official=n["sites"])
        return make_answer("해당 단계의 시각과 방법을 공고 원문에서 확인하지 못했습니다.",pages[:1],diag)
    _,_,p,rows=choice
    parts=[]
    for line,label,when,how in rows:
        parts.append(f"{label} · {date_text(when)}")
        if how:
            if len(how)>160:
                chunks=[s.strip() for s in re.split(r"[•*]",how) if s.strip()]
                relevant=[s for s in chunks if re.search(r"신청 가능|모바일 앱|온라인 제출|24시간|점심|홈페이지|에서 확인",s)]
                how=" ".join((relevant or chunks[:1])[:3])
            if how not in parts: parts.append(how)
    for r in p.records:
        if not r.cells and (("후순위" in r.text and re.search("초과|중단|받지",r.text)) or ("점심" in r.text and "제외" in r.text)):
            parts.append(r.text.lstrip("• "))
    return make_answer("\n".join(dict.fromkeys(parts)),[p],diag)

def law_search(c,n,q,clock,interactive=False):
    from dataclasses import replace
    from unicodedata import numeric
    from corpus import clean

    basis=c.law_basis(n,clock)
    version=basis["version"]
    if not version: return basis,[],[]
    kind=compact(c.describe(n,clock)["kind"])
    key_pattern=r"(?:제\d+조(?:의\d+)?|별표\d+(?:의\d+)?)"
    detail_pattern=r"(?:제?\d+항|제?\d+호|[가-하]목)"
    locator=re.compile(r"\[?("+key_pattern+r")\]?("+detail_pattern+r"*)")
    supplement=re.compile(r"("+detail_pattern+r"+)")
    entries=c.bundle(version)[0]
    directory=defaultdict(list)
    names={}
    for filename,entry in entries.items():
        title=re.match(r"^(.+?)\s+(제\d+조(?:의\d+)?|\[별표\s*\d+(?:의\d+)?\])",entry["file"])
        if title and not entry["empty"] and entry["effective"]<=basis["basis"]:
            name=compact(title[1])
            names[name]=title[1]
            directory[name,compact(title[2]).strip("[]")].append(filename)
    if not directory: return basis,[],[]

    def references(text):
        match=locator.match(text)
        if not match: return
        key,detail=match.groups()
        yield key,detail
        rest=text[match.end():]
        while join:=re.match(r"(?:및|또는|ㆍ|·|,|와|과)",rest):
            rest=rest[join.end():]
            if match:=locator.match(rest):
                key,detail=match.groups()
            elif match:=supplement.match(rest):
                part=match[1]
                # "제1항제1호 및 제2호" inherits the paragraph, not the item.
                prefix=re.match(r"제?\d+항",detail) if "호" in part and "항" not in part else None
                detail=(prefix[0] if prefix else "")+part
            else: break
            yield key,detail
            rest=rest[match.end():]

    ask=compact(q)
    requested=defaultdict(set)
    for match in locator.finditer(ask):
        for key,detail in references(ask[match.start():]):
            requested[key].add(detail)
    topics=[w for w in ("소득","자산","무주택","주택소유","선착순","전매","국외","전대","갱신","임대료","계약금","잔금","보관") if w in ask]
    authority=re.compile(r"「([^」]{1,75})」|("+ "|".join(map(re.escape,sorted(names,key=len,reverse=True)))+r")|(동법|같은법|동규칙|같은규칙)")
    actual=defaultdict(dict)
    for filename,meta in c.bundle(n["id"])[0].items():
        if meta["empty"]: continue
        notice=c.page(n["id"],filename)
        # Nested tables can split a cell from its parsed header. Read the verified
        # source as segments so that a legal name cannot leak between table cells.
        segments=re.split(r"<br\s*/?>|</(?:tr|td|th|p)>|\n|[•■]",Path(notice.source).read_text(encoding="utf8"),flags=re.I)
        for segment in segments:
            line=compact(clean(segment))
            previous=None
            for anchor in authority.finditer(line):
                written,bare,alias=anchor.groups()
                if not alias:
                    previous=(written or bare,anchor.end())
                if not previous or previous[0] not in names or anchor.start()-previous[1]>180: continue
                name=previous[0]
                for key,detail in references(line[anchor.end():]):
                    if (name,key) not in directory: continue
                    context=line[max(0,anchor.start()-42):anchor.end()+140]
                    title=compact(entries[directory[name,key][0]]["file"])
                    typed=key.startswith("별표") and bool(kind and kind in title and re.search(r"입주(?:자자?격|자선정)",title))
                    on_topic=any(w in context+title for w in topics)
                    eligibility=bool(re.search(r"입주자를?선정|선착순|주택소유(?:여부|판정)|공급대상|입주자격|신청자격|공급합니다",context))
                    if not (requested or (on_topic if topics else typed or eligibility)): continue
                    weight=100*typed+25*on_topic+8*eligibility
                    prior=actual[name,key].get(detail)
                    if prior is None or weight>prior[0]:
                        actual[name,key][detail]=(weight,notice)
    typed_keys={k for k,items in actual.items() if any(w>=100 for w,_ in items.values())}
    if typed_keys and not requested and not topics:
        actual={key:actual[key] for key in typed_keys}
    # Resolve the parent article only when the annex names it and that same
    # article explicitly refers back to the very same annex in this edition.
    relatives={}
    for (name,key),items in list(actual.items()):
        if not key.startswith("별표"): continue
        heading=compact(entries[directory[name,key][0]]["file"])
        relation=re.search(r"\((제\d+조[^()]*)관련\)",heading)
        if not relation: continue
        for art,detail in references(relation[1]):
            if (name,art) not in directory: continue
            parent=c.page(version,directory[name,art][0])
            if key not in re.findall(key_pattern,compact(" ".join(r.text for r in parent.records))): continue
            best=max(items.values(),key=lambda it:it[0])
            actual.setdefault((name,art),{}).setdefault(detail,(best[0]-1,best[1]))
            relatives[name,art]=key
    if requested:
        actual={k:v for k,v in actual.items() if k[1] in requested}
        named={m[1] or m[2] for m in authority.finditer(ask) if (m[1] or m[2]) and locator.match(ask[m.end():])}
        if named:
            actual={k:v for k,v in actual.items() if k[0] in named}
        elif re.search(r"(?:법|법률|규칙|지침|시행령)」?\[?(?:제\d+조|별표)",ask):
            return basis,[],[]
        for key,qualifiers in list(actual.items()):
            wanted=requested[key[1]]
            # A question naming a narrower paragraph must be traceable to the
            # notice at that level. An article-level hit cannot prove it.
            if "" not in wanted:
                actual[key]={part:evidence for part,evidence in qualifiers.items() if part in wanted}
                if not actual[key]: del actual[key]
    if not actual: return basis,[],[]
    query=" ".join([kind,q,*[names[name]+" "+key for name,key in actual]])
    try:
        hits,diag=searcher(c.gen).query(version,query,"bm25" if interactive else "law",.85 if interactive else 12)
    except (TimeoutError,subprocess.TimeoutExpired,subprocess.CalledProcessError,RuntimeError):
        hits,diag=[],dict(methods=["verified-corpus"],fallback=True,reason="공고문 직접 인용을 해당 판 원문에서 확인")
    hit_order={h["file"]:i for i,h in enumerate(hits)}
    def relevance(item):
        key,refs=item
        return (-max(w for w,_ in refs.values()),min((hit_order.get(f,len(hits)) for f in directory[key]),default=len(hits)))

    def clause_pages(key,details):
        selected={}
        paragraph=item=letter=None
        files=sorted(directory[key],key=lambda f:entries[f]["page"] or 0)
        for filename in files:
            law=c.page(version,filename)
            for row in law.records:
                if re.match(r"^\[(?:전문|제목|본조|시행일)",row.text): continue
                if m:=re.match(r"^(?:제\d+조(?:의\d+)?\([^)]*\)\s*)?([①-⑳㉑-㉟㊱-㊿])",row.text):
                    paragraph,item,letter=int(numeric(m[1])),None,None
                if m:=re.match(r"^(\d+)\.\s*",row.text):
                    item,letter=int(m[1]),None
                if m:=re.match(r"^([가-하])\.\s*",row.text):
                    letter=m[1]
                for detail in details:
                    para=re.search(r"(\d+)항",detail)
                    num=re.search(r"(\d+)호",detail)
                    sub=re.search(r"([가-하])목",detail)
                    if para and paragraph!=int(para[1]) or num and item!=int(num[1]) or sub and letter!=sub[1]: continue
                    if not detail and filename!=files[0]: continue
                    by_page=selected.setdefault(filename,{})
                    by_page.setdefault(detail,[]).append(row)
        return selected

    pages=[]
    origins={}
    for key,refs in sorted(actual.items(),key=relevance):
        for filename,proven in clause_pages(key,refs).items():
            law=c.page(version,filename)
            details="·".join(s for s in proven if s)
            source=next(iter(proven))
            notice=refs[source][1]
            origins[notice.url]=notice.citation()
            relation=relatives.get(key)
            context=f"{relation} 관련 조문" if relation else f"공고문 {notice.page}쪽 인용"
            label=law.label+(f" · {details}" if details else "")+" · "+context
            row_ids={r.key for rows in proven.values() for r in rows}
            pages.append(replace(law,label=label,records=[r for r in law.records if r.key in row_ids]))
        if len(pages)>=4: break
    basis["noticeSources"]=list(origins.values())
    return basis,pages[:4],[diag]

def related(pages,q,markers=(),limit=4):
    words=terms(q)+list(markers)
    ranked=[]
    for i,p in enumerate(pages):
        for j,line in enumerate(p.records):
            if len(line.text)<8: continue
            score=sum(2 for w in words if compact(w) in compact(line.text))
            if score: ranked.append((score,-i,-j,p,line))
    ranked.sort(key=lambda x:x[:3],reverse=True)
    return [(v[3],v[4]) for v in ranked[:limit]]

MARKET_RENT=re.compile(r"시중\s*시세의?\s*\d+(?:\.\d+)?\s*%"
                       r"\s*(?:\(임대보증금\s*[\d,.]+\s*만?\s*원\))?")

def question_ranks(q):
    groups=re.findall(r"(?<!\d)([1-9](?:\s*[,·ㆍ/와과]\s*[1-9])*)\s*순위",q)
    return list(dict.fromkeys(int(d) for group in groups for d in re.findall(r"[1-9]",group)))

def rent_terms(pages,diag,q):
    """Read market-rate terms with their adjacent table headers."""
    for page in pages:
        for header,row in zip(page.records,page.records[1:]):
            if (not row.cells or row.cells[0]!="임대조건" or header.cells[:1]!=("구분",)
                    or header.section!=row.section or len(header.cells)!=len(row.cells)):
                continue
            terms=list(zip(header.cells[1:],row.cells[1:]))
            if not terms or not all(MARKET_RENT.fullmatch(value) for _,value in terms):
                continue
            ranks=set(question_ranks(q))
            if ranks and all("순위" in label for label,_ in terms):
                terms=[(label,v) for label,v in terms if ranks.intersection(question_ranks(label))]
                if not terms: return make_answer("공고의 임대조건 표에서 요청한 순위의 금액을 확인하지 못했어요.",[page],diag)
            text=[f"{label} · {value}" for label,value in terms]
            text.append("이 표에는 주택별 월 임대료가 원 단위로 나와 있지 않아요.")
            if any("임대조건" in r.text and "주택내역" in r.text and "참조" in r.text for r in page.records):
                text.append("원하는 주택의 금액은 공고에 안내된 첨부 ‘주택내역’에서 확인해 주세요.")
            return make_answer("\n".join(text),[page],diag)

def rent_conversion_rate(pages,diag,q):
    """Keep the direction, annual rate and limit attached to the same clause."""
    plain=compact(q)
    if re.search(r"대출|상환|융자|연체|대여|보증보험",plain):
        return make_answer("공고의 임대조건에서 질문하신 금융상품이나 비용의 전환이율을 확인할 수 없어요.",[],diag)
    reverse=re.search(r"감액|반대|역전환|보증금(?:을|이)?(?:줄|낮|내리|내려|깎)"
                      r"|(?:월세|임대료)(?:를|가)?(?:늘|높|올리|올려|오르)"
                      r"|보증금(?:을|에서|→)?(?:월세|월?임대료)(?:로|전환)"
                      r"|(?:월세|임대료)로(?:임대)?보증금",plain)
    for page in pages:
        for row in page.records:
            clause=compact(row.text)
            if "임대조건" not in compact(row.section) or "임대보증금-월임대료전환" not in clause:
                continue
            step=re.search(r"임대보증금을([\d,.]+만?원)단위로증액하여월임대료를낮출",clause)
            rate=re.search(r"\(증액전환이율\)연(\d+(?:\.\d+)?%)",clause)
            cap=re.search(r"\(전환한도\)기본월임대료의최대(\d+(?:\.\d+)?%)를보증금으로전환",clause)
            if not (step and rate and cap): continue
            if reverse:
                return make_answer("이 조항에서는 보증금을 줄이고 월 임대료를 높이는 방향의 전환이율을 확인할 수 없어요.",[page],diag)
            text=[f"보증금을 {step[1]} 단위로 늘려 월 임대료를 낮출 때 적용하는 전환이율은 연 {rate[1]}예요.",
                  f"기본 월 임대료의 최대 {cap[1]}까지 보증금으로 전환할 수 있어요."]
            if "월임대료는주택별월임대료하한기준액이하로낮아질수없음" in clause:
                text.append("월 임대료를 주택별 하한기준액 이하로 낮출 수는 없어요.")
            if any(r.section==row.section and "전환이율,하한기준액등은실제적용시점에변동" in compact(r.text)
                   for r in page.records):
                text.append("전환이율과 하한기준액은 실제 적용 시점에 달라질 수 있어요.")
            return make_answer(" ".join(text),[page],diag)
    return make_answer("확인한 공고 원문에서 해당 방향의 전환이율과 적용 단위를 확인할 수 없어요.",[],diag)

def document_list(c,nid,q,pages,diag):
    """Keep document names with the audience assigned by the same table."""
    groups=["대학생","취업준비생","예비신혼부부","신혼부부","고령자","한부모","수급자","차상위","대리인"]
    group=next((name for name in groups if name in q),None)

    def collect(candidates):
        found=[]
        for p in candidates:
            for line in p.records:
                cols=[i for i,h in enumerate(line.heads) if compact(h) in ("제출서류","구비서류","신청서류")]
                if not cols or len(line.cells)<=cols[-1]: continue
                unit=line.cells[cols[-1]].lstrip("• ")
                scope=" ".join((line.section,*line.cells[:cols[-1]]))
                if group:
                    if group not in compact(scope): continue
                elif not re.search(r"공통|기본서류|필수제출",compact(scope+" "+unit)):
                    continue
                if not unit or unit in ("공통","대상자") or "해당자만" in compact(unit) and not group: continue
                if not group and any(re.search(r"해당자|대상자만",cell) for cell in line.cells[:cols[-1]]): continue
                issuer=next((v for h,v in zip(line.heads,line.cells) if compact(h)=="발급처" and v),"")
                extra=next((v for h,v in zip(line.heads,line.cells) if re.search(r"비고|내용|유의사항",compact(h)) and v),"")
                caveats=[s.strip() for s in re.split(r"[*•※]",extra) if re.search(r"현장|온라인|생략|면제|미제출|해당자만",s)]
                output=unit+(" · "+issuer if issuer else "")
                if caveats: output+=" ("+caveats[0]+")"
                found.append((p,output))
        return found

    result=collect(pages)
    if not result:
        result=collect(c.page(nid,name) for name in c.bundle(nid)[0])
        if result:
            diag.append(dict(methods=["verified-corpus"],fallback=True,reason="대상별 서류 표 보완"))
    if result:
        result.sort(key=lambda row:(row[0].attachment or 0,row[0].page or 0))
        label=group+" 자격으로 제출할 서류" if group else "공고문 표에서 확인한 공통 제출서류"
        return make_answer(label+"입니다.\n"+"\n".join("• "+v for v in dict.fromkeys(v for _,v in result)),
                           [p for p,_ in result],diag)
    description=(group or "공통")+" 제출서류 표에서 필요한 항목을 확인하지 못했습니다."
    return make_answer(description,[],diag)

def follow_up(profile,alternate=False):
    if alternate and "student" not in profile:
        return "현재 대학교에 재학 중이거나 입학·복학 예정이신가요?"
    if "home" not in profile: return "본인 명의로 소유한 주택이 있으신가요?"
    return "어느 공급 유형의 신청 자격을 확인하고 싶으세요?"

DETAIL_TOPICS=("재계약","갱신","예외","별도","완화","대학생","취업준비","순위","배점","소득","자산","자동차",
               "무주택","주택보유","주택소유","부모","거주지","거주기간","지역","혼인","나이","연령","연봉",
               "외국인","재외국민","법인","미성년","주차","임대료","임대기간","보증금","면적","반려동물","동물","전환")

def general_eligibility(q):
    plain=compact(q)
    if re.search(r"재계약|갱신|예외|별도|완화|대학생|취업준비|순위|배점|법인|특례|미성년|부모|외국인|재외국민",plain):
        return False
    if re.search(r"(?:무주택|혼인|소득|자산|자동차|보증금|임대료|나이|연령|거주|연봉)(?:의|은|는|이|가)?(?:기준|한도|조건|요건|얼마|어떻게|어디)|주차|반려동물",plain):
        return False
    return bool(re.search(r"(?:신청|청약|입주|지원|개인)자격|자격(?:과|이|은|을|요건|조건|확인|좀|알려|궁금)|"
                          r"(?:신청|지원|입주|청약)(?:할수있|가능|할조건|해도)|(?:내|제)조건|"
                          r"(?:신청|지원|청약)조건|^(?:조건|자격)[?!.]*$",plain))

def detail_answer(pages,diag,q,profile):
    """Select a complete scoped table row or sentence that answers the requested topic."""
    ranks=question_ranks(q)
    topics=[word for word in DETAIL_TOPICS if word in compact(q)]
    renewal=any(w in topics for w in ("재계약","갱신"))
    for page in pages:
        if renewal: break
        rules=youth_rules(page)
        if not rules: continue
        if ranks and (res:=rank_answer(page,rules,ranks,profile)):
            res["diagnostics"]=diag
            if len(ranks)==1: res["assessmentRank"]=ranks[0]
            return res
        if ("순위" in topics and not ranks) or (topics and set(topics)<={"소득","자산","자동차","연봉","부모"}
                                                and any(w in topics for w in ("소득","자산","자동차","연봉"))):
            result=youth_brief(page,rules,profile,pages)
            if re.search(r"차이|구분|비교|종류|순위별",q):
                result["text"]=rank_overview(rules)+"\n"+result["text"]
            result["diagnostics"]=diag
            return result
        if "부모" in topics and re.search(r"무주택|주택|집",q) and rules["parentsMayOwn"]:
            return make_answer("이 공고는 신청자 본인의 무주택 여부를 봐요. 부모가 주택을 소유해도 신청할 수 있어요. "
                               "미혼·연령 또는 대체 자격과 해당 순위 요건도 함께 확인해야 해요.",[page],diag,"확인필요")
        if set(topics)<={"예외","별도","나이","연령","혼인","대학생","취업준비"} and any(
                w in topics for w in ("예외","별도","대학생","취업준비","나이","연령")):
            low,high=rules["age"]
            years=rules["graduateYears"]
            text=(f"공고일 기준 {low}~{high}세에 해당하지 않아도 대학 재학생(입학·복학 예정 포함)은 대학생 자격을 볼 수 있어요. "
                  f"고교·대학 등을 졸업·중퇴한 지 {years}년 이내이고 미취업이면 취업준비생 경로가 있어요. "
                  "미혼·본인 무주택과 해당 순위의 요건도 충족해야 해요.")
            return make_answer(text,[page],diag,"확인필요","현재 대학교에 재학 중이거나 입학·복학 예정이신가요?",
                               nextField="student",choices=["재학 중이에요","학생이 아니에요"])
    hits=[]
    for page in pages:
        for row in page.records:
            if ranks:
                if not row.cells or compact(row.cells[0]) not in {f"{r}순위" for r in ranks}: continue
                if len(row.text)<=260 and any(w in compact(row.text) for w in topics if w!="순위"):
                    hits.append((len(topics),page,row.text))
                continue
            for cell in dict.fromkeys(row.cells or (row.text,)):
                for part in re.split(r"[•※]|(?<=[다요][.])\s+",cell):
                    part=part.strip(" -*")
                    if not 12<=len(part)<=230: continue
                    normalized=compact(part)
                    if renewal and not re.search(r"재계약|갱신",normalized): continue
                    if not renewal and re.search(r"재계약|갱신",normalized): continue
                    if not re.search(r"(?:[다요음함능불가]|[.)])$",part): continue
                    score=sum(w in normalized for w in topics)
                    if renewal and re.search(r"자격|무주택",q):
                        score+=2*bool(re.search(r"무주택|자격(?:을|이|요건)",normalized))
                    if score: hits.append((score,page,part))
    hits.sort(key=lambda h:h[0],reverse=True)
    unique={}
    for _,page,part in hits:
        unique.setdefault(part,page)
        if len(unique)==2: break
    if unique:
        return make_answer("\n".join(unique),unique.values(),diag,"확인필요")
    return make_answer("이 질문에 맞는 근거를 공고에서 확인하지 못했어요. 궁금한 조건을 조금 더 구체적으로 알려주시겠어요?",[],diag,"확인필요")

def consult(nid,q,profile=None,clock=None,deep=False,interactive=False):
    t=time.perf_counter()
    c,clock=active(),clock or now()
    n=c.notices[nid]
    kind=intent(q)
    profile=profile or {}
    if kind=="자격" and general_eligibility(q):
        return brief_result(c,nid,profile)
    if kind=="자격" and not any(topic in compact(q) for topic in DETAIL_TOPICS):
        result=make_answer("이 공고에서 어떤 내용을 확인할까요? 신청 자격, 접수 일정, 제출서류 중 궁금한 내용을 알려주세요.",[],[],"확인필요")
        result["searchMs"]=round((time.perf_counter()-t)*1000,1)
        return result,[]
    pages,diag=pick_pages(c,nid,q,kind,deep,interactive)
    if kind in STAGES:
        result=stage(c,n,q,kind,pages,diag)
    elif kind=="서류목록":
        result=document_list(c,nid,q,pages,diag)
    elif kind=="임대금액":
        result=rent_terms(pages,diag,q) or detail_answer(pages,diag,q,profile)
    elif kind=="전환이율":
        result=rent_conversion_rate(pages,diag,q)
    elif kind=="법령":
        basis,laws,ld=law_search(c,n,q,clock,interactive)
        text=f"게시일 {basis['posted']} · 원 공고일 {basis['basis'] or '미확인'}"
        text+="\n"+"\n".join(p.label for p in laws) if laws else "\n이 질문에 적용할 조문은 추가 확인이 필요합니다."
        result=make_answer(text,laws,diag+ld,law=basis)
    else:
        result=detail_answer(pages,diag,q,profile)
    result["searchMs"]=round((time.perf_counter()-t)*1000,1)
    return result,pages
