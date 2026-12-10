"""Independent check for the natural-person public-sale eligibility route.

Only a closed, complete notice section can produce a definitive result. A
model cannot declare a section complete or supply its own thresholds.
"""
import re
from pathlib import Path

from corpus import clean


APPLICANT = ("개인", "기관·법인")
RESIDENCY = ("공고일부터 입주일까지 주민등록표상 국내 거주 확인", "계약일 주민등록표상 국내 미거주")


def normalize(text):
    return re.sub(r"[\s•■※]", "", text).replace("ㆍ","·")


QUALIFICATION = re.compile(
    r"(?:분양)?계약체결일기준국내(?:\(전국\))?거주(?:만)?(\d{1,3})세이상의성년자"
    r"\(주민등록표(?:등본)?기준\)(?:및|와)기관·법인[.]?"
)
SECTION_TITLE = re.compile(r"\d+[.)]신청자격")
WAIVED = {
    "주택소유여부", "소득및자산요건", "거주지역", "신청자의입주자저축가입여부", "과거당첨사실여부",
}
QUALIFIERS = re.compile(
    r"미성년자|미성년인|예외|특례|다만|기관추천|특별공급|우선공급|일반공급|입주순위|"
    r"(?<!\d)\d+순위|외국인|재외국민|해외체류|제외대상|신청(?:이)?불가|신청할수없|"
    r"(?:신청자격|계약자격|공급자격|입주자격).{0,22}(?:제외|제한)|(?:신청|공급)대상에서제외|"
    r"(?:한하여|자만|자에게만|세대만)(?:신청|지원|공급)|(?:신청|지원|공급)할수있는사람은"
)


def exemption_clause(text):
    groups, sep, rest=text.partition("를불문하며,")
    if not sep: return False
    return (set(groups.split(","))==WAIVED and
            rest=="계약체결시에도재당첨제한및당첨자관리등이적용되지않습니다.자격요건충족여부는주민등록표등본으로판단합니다.")


def route_section(page):
    """Require an explicit numbered section and its next numbered heading."""
    records=page.records
    for index,line in enumerate(records):
        heading=normalize(line.text)
        if not SECTION_TITLE.fullmatch(heading):
            continue
        end=next((j for j in range(index+1,len(records)) if re.match(r"^\d+[.)]\D",normalize(records[j].text))),None)
        if end is None:
            return None
        clauses=records[index+1:end]
        if len(clauses)!=3 or any(r.cells or r.section!=line.section for r in clauses):
            return None
        first,second,third=(normalize(r.text) for r in clauses)
        condition=QUALIFICATION.fullmatch(first)
        if (not condition or not exemption_clause(second) or
                third!="신청자격은공고일부터입주시까지유지하여야합니다."):
            return None
        return int(condition[1]),clauses
    return None


def assess(c, nid, entries, profile, question):
    """Return decision, scope, proof line IDs and at most one follow-up.

    c is the active Corpus. entries has the same {id: (text, Page)} shape
    as models.pack; a caller checking a model must restrict it to the
    current answer's cited IDs. Profile facts are self-reported specifically
    for the published reference period. Current age/address are insufficient.
    """
    result={"decision":"확인필요","scope":"개인 경로의 신청 자격","refs":[],"followUp":None}
    def unknown(question=None):
        return {**result,"followUp":question}
    if (nid not in c.notices or not entries or
            not re.search(r"자격|신청|지원|청약",question) or
            re.search(r"순위|발표|당첨|배점|시각|서류|법령|기관|법인|미성년|예외|특례",question)):
        return unknown()
    if not any(getattr(page,"target",None)==nid and QUALIFICATION.fullmatch(normalize(text))
               for text,page in entries.values()):
        return unknown()
    notice=c.notices[nid]
    if len(notice.get("files",[]))!=1 or "정정" in notice["title"]:
        return unknown()

    matches=[]
    headings=0
    for name,metadata in c.bundle(nid)[0].items():
        if metadata.get("empty"): return unknown()
        page=c.page(nid,name)
        # Raw, hash-verified page text also covers nested HTML that may not
        # survive table normalization. Recognizable alternate clauses veto.
        raw=normalize(clean(Path(page.source).read_text(encoding="utf8")))
        if QUALIFIERS.search(raw): return unknown()
        headings+=sum(bool(SECTION_TITLE.fullmatch(normalize(line.text))) for line in page.records)
        section=route_section(page)
        if section: matches.append((page,section))
    if headings!=1 or len(matches)!=1: return unknown()
    page,(age_limit,clauses)=matches[0]
    for clause in clauses:
        proof=entries.get(clause.key)
        if (not proof or len(proof)!=2 or proof[0]!=clause.text or proof[1].target!=nid
                or proof[1].source!=page.source):
            return unknown()
    result["refs"]=[clause.key for clause in clauses]
    if profile.get("applicantKind") not in APPLICANT:
        return unknown("기관·법인을 대표하지 않고 본인 개인 자격으로 신청하시나요?")
    if profile["applicantKind"]!="개인": return unknown()
    age=profile.get("registryAgeAtNotice")
    contract_age=profile.get("registryAgeAtContract")
    residence=profile.get("registryResidencePeriod")
    for age_value in (age,contract_age):
        if age_value is not None and (type(age_value) is not int or age_value<0):
            return unknown()
    if age is not None and contract_age is not None and contract_age<age:
        return unknown()
    if (contract_age is not None and contract_age<age_limit) or residence==RESIDENCY[1]:
        return {**result,"decision":"불가"}
    if age is None or age<age_limit:
        return unknown("모집 공고일에 주민등록표상 만 나이가 어떻게 되시나요?")
    if residence!=RESIDENCY[0]:
        return unknown("공고일부터 계약일을 포함해 입주 시까지 주민등록표상 국내 거주 요건을 충족하는지 확인하셨나요?")
    return {**result,"decision":"가능"}
