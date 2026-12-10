"""Public housing feed adapters used only by the operator's update command."""
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError, URLError

LH = "https://apis.data.go.kr/B552555/lhLeaseNoticeInfo1/lhLeaseNoticeInfo1"
MYHOME = "https://apis.data.go.kr/1613000/HWSPR02/"
LAW = "https://www.law.go.kr/DRF/"
NAMES = (("공공주택 특별법 시행규칙","law"),("주택공급에 관한 규칙","law"),("공공주택 업무처리지침","admrul"))
HOSTS = {"apis.data.go.kr","apply.lh.or.kr","www.lh.or.kr","myhome.go.kr","www.myhome.go.kr",
         "files.myhome.go.kr","www.law.go.kr","law.go.kr","open.law.go.kr"}

class SourceError(RuntimeError):
    """Messages may include service type and HTTP status, never a credential-bearing URL."""

class LawAccessError(SourceError):
    def __init__(self,message,list_ok,matches=None):
        super().__init__(message)
        self.list_ok=list_ok
        self.matches=matches

def official(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http","https") or parts.hostname not in HOSTS or parts.username or parts.password or parts.port not in (None,443):
        raise SourceError("공식 원문 주소 검증 실패")
    return parts._replace(scheme="https",fragment="").geturl()

class OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        safe = official(newurl)
        if re.search(r"[?&](?:servicekey|oc)=",req.full_url,re.I) and urlsplit(safe).hostname != urlsplit(req.full_url).hostname:
            raise SourceError("인증 요청의 외부 호스트 리디렉션 거절")
        return super().redirect_request(req,fp,code,msg,headers,safe)

def fetch(url,params=None,limit=65*1024*1024,timeout=30,**_):
    """The caller supplies the Decoding value. Only this layer encodes the query."""
    target = official(url)
    if params:
        target += ("&" if "?" in target else "?") + urlencode(params)
    try:
        req = Request(target,headers={"Accept":"*/*","User-Agent":"Dzip/1.0"})
        with build_opener(OfficialRedirect()).open(req,timeout=timeout) as resp:
            blob = resp.read(limit+1)
            if len(blob)>limit: raise SourceError("공식 응답 크기 제한 초과")
            return blob,resp.headers.get("Content-Type","")
    except HTTPError as exc:
        raise SourceError(f"공식 API HTTP {exc.code}") from None
    except (URLError,TimeoutError,ConnectionError):
        raise SourceError("공식 API 네트워크 연결 실패") from None

def decoded(get,url,params):
    raw,_ = get(url,params,limit=24*1024*1024)
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (ValueError,UnicodeError):
        raise SourceError("공식 API JSON 형식 또는 계정 권한 확인 필요") from None

def rows_and_count(service,page,size,start,end,key,get=fetch):
    if service=="lh":
        obj=decoded(get,LH,dict(ServiceKey=key,PAN_ST_DT=start.strftime("%Y%m%d"),PAN_ED_DT=end.strftime("%Y%m%d"),PAGE=page,PG_SZ=size))
        groups={k:v for group in obj for k,v in group.items()}
        head=groups["resHeader"][0]
        if head.get("SS_CODE")!="Y": raise SourceError("LH 승인 상태·결과 코드 확인 필요")
        rows=groups.get("dsList") or []
        # An empty page after a positive count is rejected by paginate.
        total=int(rows[0]["ALL_CNT"]) if rows else int(head.get("ALL_CNT",0))
        if any(int(r["ALL_CNT"])!=total for r in rows): raise SourceError("LH 응답 내 합계 변동")
    else:
        operation={"rent":"rsdtRcritNtcList","sale":"ltRsdtRcritNtcList"}[service]
        obj=decoded(get,MYHOME+operation,dict(serviceKey=key,yearMtBegin=start.strftime("%Y%m"),
                    yearMtEnd=end.strftime("%Y%m"),pageNo=page,numOfRows=size))["response"]
        if str(obj["header"].get("resultCode")) not in ("0","00"):
            raise SourceError("마이홈 "+service+" 승인 상태·결과 코드 확인 필요")
        body=obj["body"]
        items=body.get("item") or []
        rows=[items] if isinstance(items,dict) else items
        total=int(body["totalCount"])
    if not isinstance(rows,list) or total<0: raise SourceError("행·합계 형식 오류")
    serialized=unquote(json.dumps(rows,ensure_ascii=False))
    if key and (key in serialized or re.search(r"[?&](?:servicekey|oc)=",serialized,re.I)):
        raise SourceError("공식 API가 인증값을 포함한 행을 반환했습니다")
    return rows,total

def paginate(read_page,size=100):
    result,keys=[],set()
    expected=None
    page=1
    while True:
        rows,total=read_page(page,size)
        if expected is None: expected=total
        if total!=expected: raise SourceError("수집 중 전체 건수 변동")
        if len(rows)>size or len(result)+len(rows)>total or (len(result)+len(rows)<total and len(rows)!=size):
            raise SourceError("누락된 행 또는 페이지")
        for row in rows:
            identity={k:v for k,v in row.items() if k.lower() not in ("rnum","rownum")}
            fingerprint=hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False).encode()).digest()
            if fingerprint in keys: raise SourceError("반복된 페이지 또는 행")
            keys.add(fingerprint)
        result.extend(rows)
        if len(result)==total: return result
        page+=1

def publication_date(row,service):
    s=str(row.get("PAN_NT_ST_DT" if service=="lh" else "rcritPblancDe",""))
    try: return date.fromisoformat(re.sub(r"[./-]","",s))
    except ValueError: raise SourceError("게시일 형식 오류") from None

def feeds(start,end,key,get=fetch):
    rows={s:[] for s in ("lh","rent","sale")}
    first=start
    while first<=end:
        # MyHome uses whole calendar months. Each month is requested exactly once.
        following=(first.replace(day=28)+timedelta(days=4)).replace(day=1)
        last=min(end,following-timedelta(days=1))
        for svc,items in rows.items():
            read_page=lambda page,size:rows_and_count(svc,page,size,first,last,key,get)
            items.extend(r for r in paginate(read_page) if first<=publication_date(r,svc)<=last)
        first=following
    return rows

def xml(get,url,params):
    raw,_=get(url,params,limit=32*1024*1024)
    try: doc=ET.fromstring(raw)
    except ET.ParseError: raise SourceError("법령 API XML 또는 등록 IP·접근 권한 확인 필요") from None
    if doc.tag.lower()=="html" or doc.find(".//오류메시지") is not None:
        raise SourceError("법령 API 등록 IP·목록/본문 권한 확인 필요")
    return doc

def probe_law(name,target,oc,get=fetch):
    try:
        listing=xml(get,LAW+"lawSearch.do",dict(OC=oc,target=target,type="XML",query=name,display=100))
    except SourceError as e:
        raise LawAccessError("법령 목록 · "+str(e),False) from None
    count=listing.findtext("totalCnt")
    if not count or not count.isdecimal() or int(count)==0:
        raise LawAccessError("법령 목록 권한 또는 검색 결과 확인 필요",False)
    law=target=="law"
    title_tag="법령명한글" if law else "행정규칙명"
    seq_tag="법령일련번호" if law else "행정규칙일련번호"
    records=[r for r in listing if (r.findtext(title_tag) or "").replace(" ","")==name.replace(" ","")]
    id_value=next((r.findtext(seq_tag) for r in records if (r.findtext(seq_tag) or "").isdecimal()),None)
    if not id_value: raise LawAccessError("법령 목록에서 요청한 판의 식별자 미확인",False,int(count))
    params={"OC":oc,"target":target,"type":"XML","MST" if law else "ID":id_value}
    try:
        body=xml(get,LAW+"lawService.do",params)
    except SourceError as e:
        raise LawAccessError("법령 본문 · "+str(e),True,int(count)) from None
    bodyname=body.findtext(".//"+title_tag)
    if not bodyname or bodyname.replace(" ","")!=name.replace(" ","") or not any((n.text or "").strip() for n in body.iter() if n.tag in ("조문내용","조문제목","조문본문")):
        raise LawAccessError("법령 본문 권한 또는 원문 형식 확인 필요",True,int(count))
    return dict(title=name,type=target,matches=int(count),list=True,body=True)
