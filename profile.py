import re
from decision import RESIDENCY

REGIONS = "서울 부산 대구 인천 광주 대전 울산 세종 경기 강원 충북 충남 전북 전남 경북 경남 제주".split()
FIELDS = {"age":"나이", "marriage":"혼인", "income":"연봉", "home":"주택", "residence":"거주지",
          "region":"희망 지역", "family":"가구원", "student":"재학", "job":"취업 상태",
          "applicantKind":"신청 주체","registryAgeAtNotice":"공고일 등본상 만 나이",
          "registryAgeAtContract":"계약일 등본상 만 나이","registryResidencePeriod":"등본상 거주 요건",
          "rank":"확인 중인 순위","rankUnknown":"순위 미확인","priorityGroup":"우선 자격",
          "assessmentFamilySize":"이번 순위의 심사 인원","assessmentMonthlyIncome":"심사 월평균소득",
          "assessmentAssets":"심사 총자산","assessmentCar":"심사 자동차가액"}
AMOUNT_LABELS = {
    "combinedIncome": "본인·부모 월평균소득", "combinedAssets": "본인·부모 총자산",
    "combinedCar": "본인·부모 자동차가액", "ownIncome": "본인 월평균소득",
    "ownAssets": "본인 총자산", "ownCar": "본인 자동차가액",
}
INTAKE_OPTIONS = {
    "residentStatus": ("일반 내국인", "주민등록한 재외국민 거주자", "그 밖의 재외국민", "외국 국적자"),
    "benefitHolder": ("본인", "부모"),
    "householdHome": ("세대원 모두 무주택", "주택을 소유한 세대원 있음"),
}
CAR_OWNERSHIP = {"combinedCarOwned": "combinedCar", "ownCarOwned": "ownCar"}
CAR_CHOICES = ("차량 없음", "차량 있음", "모르겠어요")
BOOL_FIELDS = {"recentGraduate", "sameRegistry", "singleParentCertificate", *CAR_OWNERSHIP}
INTAKE_LABELS = {
    **AMOUNT_LABELS, "combinedCount": "본인·심사 대상 부모 인원", "residentStatus": "국적·거주 구분",
    "benefitHolder": "급여·차상위 자격 보유자", "recentGraduate": "공고의 졸업·중퇴 기간 요건",
    "sameRegistry": "부모와 주민등록표 등재", "singleParentCertificate": "본인 명의 한부모가족증명서 발급",
    "householdHome": "심사 대상 세대의 주택 보유",
    "combinedCarOwned": "본인·심사 대상 부모의 차량 보유", "ownCarOwned": "본인의 차량 보유",
}
FIELDS.update(INTAKE_LABELS)
REGION = "(" + "|".join(REGIONS) + ")"

AREA_NAMES = {
    "서울": "서울시 서울특별시", "부산": "부산시 부산광역시", "대구": "대구시 대구광역시",
    "인천": "인천시 인천광역시", "광주": "광주광역시", "대전": "대전시 대전광역시",
    "울산": "울산시 울산광역시", "세종": "세종시 세종특별자치시", "경기": "경기도",
    "강원": "강원도 강원특별자치도", "충북": "충청북도", "충남": "충청남도",
    "전북": "전라북도 전북특별자치도", "전남": "전라남도", "경북": "경상북도",
    "경남": "경상남도", "제주": "제주도 제주특별자치도",
}
AREA_CODE = {name: code for code, names in AREA_NAMES.items() for name in [code, *names.split()]}
PLACE = r"(?P<place>" + "|".join(sorted(AREA_CODE, key=len, reverse=True)) + r")"
PLACE += (r"(?:(?:에(?:서)?)?\s*(?P<live>거주(?:자|\s*중|해요|합니다|하고\s*있(?:어요|습니다))?"
          r"|살아요|살고\s*있(?:어요|습니다)|삽니다)"
          r"|(?:을|를|에서|으로|로)?\s*(?P<want>희망(?:해요|합니다)?|원해요))?")
AGE = r"(?:만\s*)?(?P<age>[1-9][0-9]{0,2})\s*(?:세|살)"
SEPARATOR = r"(?:이고|이고요)?\s*[,·/]?\s*"
SHORT_PROFILES = tuple(re.compile(r"(?:저는\s*)?" + body + r"(?:입니다|이에요|예요|이요|요)?[.!]?")
                       for body in (AGE + SEPARATOR + PLACE, PLACE + SEPARATOR + AGE, PLACE))

def compact_profile(text, location_field="region"):
    """Read a complete age/location introduction or a single place answer."""
    text = text.strip()
    for pattern in SHORT_PROFILES:
        match = pattern.fullmatch(text)
        if not match:
            continue
        age = match.groupdict().get("age")
        if age and int(age) >= 120:
            return {}
        location = "residence" if match["live"] else "region" if match["want"] else location_field
        facts = {location: AREA_CODE[match["place"]]}
        if age:
            return {"age": int(age), **facts}
        return facts
    return {}

def new_profile_facts(text, pending_field=None):
    """Recognize a standalone new introduction, after giving the current question priority."""
    if pending_field in ("age", "registryAgeAtNotice", "registryAgeAtContract",
                         "residence", "region", "registryResidencePeriod"):
        return {}
    facts = compact_profile(text)
    return facts if "age" in facts else {}

def extract(text, location_field="region"):
    short = compact_profile(text, location_field)
    if short:
        return short
    p = {}
    m = re.search(r"(?<!\d)(\d{1,3})\s*(?:세|살)(?!대)", text)
    if m and 0<int(m[1])<120:
        p["age"] = int(m[1])
    for term in ("미혼","기혼","이혼","사별"):
        if term in text and not re.search(term+r"(?:이|은)?\s*아니",text):
            p["marriage"] = term
    m = re.search(r"(?:제\s*|본인\s*)?(?:연봉|연소득)\s*(?:이|은|는)?\s*([\d,]+(?:\.\d+)?)\s*(천만|억|백만|만|원)?",text)
    if m and not re.search(r"(부모|어머니|아버지|기준|한도)(?:님|의)?\s*$",text[:m.start()]):
        val = float(m[1].replace(",",""))
        unit = m[2] or ("원" if val>=100000 else "만")
        p["income"] = round(val*{"억":10000,"천만":1000,"백만":100,"만":1,"원":.0001}[unit])
    if not re.search(r"부모.{0,6}(무주택|주택|집)|무주택.{0,5}(?:기준|질문|조건|인가요|아니)",text):
        if re.search(r"무주택(?:이에요|입니다|이야|이고|자(?:입니다|예요)?|[\s,·.]|$)|(?:집|주택)(?:이|은)?\s*없",text):
            p["home"] = "무주택"
        elif re.search(r"유주택|(?:제|본인)\s*(?:명의|소유).{0,4}(?:집|주택)|주택을\s*(?:소유|보유)하고",text):
            p["home"] = "주택 보유"
    m = re.search(REGION+r"(?:특별시|광역시|시|도)?(?:에서?|에)?\s*(?:거주|살[고아아요]|사는데|삽니다)",text)
    if m:
        p["residence"] = m[1]
    if re.search(r"어디든|전국|지역.{0,6}(관계없|무관|상관없|상관.?없|관계.?없)",text):
        p["region"] = "전국"
    else:
        for region in REGIONS:
            if re.search(region+r"(?:에서?|으로|로)?\s*(?:공고\s*)?(?:추천|희망|원해|찾)",text) or text.strip()==region:
                p["region"] = region
    if re.search(r"(재학\s*중|재학생이에요|대학생입니다|대학생이에요)",text):
        p["student"]="재학"
    if re.search(r"재학.{0,3}(아니|않)|학생이\s*아니",text):
        p["student"]="해당 없음"
    if re.search(r"취업준비생(?:이에요|입니다)|미취업(?:이에요|입니다)",text):
        p["job"]="미취업"
    m=re.search(r"(?<!\d)(\d{1,2})\s*인\s*가구|(?:가구원|가족)\s*(?:수)?\s*(?:은|는|이)?\s*(?:총\s*)?(\d{1,2})\s*명",text)
    if m and 1<=int(m[1] or m[2])<=30: p["family"]=int(m[1] or m[2])
    if re.search(r"개인\s*자격으로\s*신청(?:해요|합니다|할게요)",text): p["applicantKind"]="개인"
    for word,field in (("공고일","registryAgeAtNotice"),("계약일","registryAgeAtContract")):
        age=re.search(word+r"(?:에|의)?\s*(?:주민등록표|등본)상\s*만\s*(\d{1,3})\s*(?:세|살)",text)
        if age and int(age[1])<120: p[field]=int(age[1])
    for v in RESIDENCY:
        if text.strip()==v: p["registryResidencePeriod"]=v
    return p

def summary(p):
    parts = []
    for k,v in p.items():
        if k not in FIELDS: continue
        if k=="income": parts.append(f"연봉 {v:,}만 원")
        elif k=="age": parts.append(f"{v}세")
        elif k=="family": parts.append(f"{v}인 가구")
        elif k=="rank": parts.append(f"{v}순위")
        elif k=="rankUnknown": parts.append("순위 미확인")
        elif k=="assessmentFamilySize": parts.append(f"심사 인원 {v}명")
        elif k in AMOUNT_LABELS or k in ("assessmentMonthlyIncome","assessmentAssets","assessmentCar"):
            parts.append(f"{FIELDS[k]} {v:,}원")
        elif k=="combinedCount": parts.append(f"{FIELDS[k]} {v}명")
        elif k in BOOL_FIELDS: parts.append(f"{FIELDS[k]} {'예' if v else '아니요'}")
        elif k in INTAKE_OPTIONS: parts.append(f"{FIELDS[k]} · {v}")
        elif k in ("registryAgeAtNotice","registryAgeAtContract"): parts.append(f"{FIELDS[k]} {v}세")
        elif k in ("residence","region"): parts.append(f"{FIELDS[k]} {v}")
        else: parts.append(str(v))
    return " · ".join(parts)

def eligible_candidate(n,p):
    if n["status"]=="마감":
        return False
    if p.get("region") and p["region"]!="전국" and p["region"] not in (n["region"]+n["title"]):
        return False
    title = n["title"]
    if re.search("청년|기숙사",title) and p.get("age",0)>39 and p.get("student")!="재학" and p.get("job")!="미취업":
        return False
    if "고령자" in title and p.get("age",100)<65: return False
    if re.search("신혼|신생아",title) and p.get("marriage")=="미혼": return False
    return True
