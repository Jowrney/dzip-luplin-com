"""Parse a short reply in the context of the question actually shown to the applicant."""
import re
from decimal import Decimal, InvalidOperation

from profile import AMOUNT_LABELS, BOOL_FIELDS, CAR_CHOICES, CAR_OWNERSHIP, FIELDS, INTAKE_LABELS, INTAKE_OPTIONS, compact_profile, extract
from decision import APPLICANT, RESIDENCY

# These answers depend on the selected notice and income assessment group.
SCOPED = {"rank", "rankUnknown", "priorityGroup", "assessmentFamilySize",
          "assessmentMonthlyIncome", "assessmentAssets", "assessmentCar", "deferredFields", *INTAKE_LABELS}
MONEY = {"assessmentMonthlyIncome", "assessmentAssets", "assessmentCar", *AMOUNT_LABELS}
GROUPS = ("수급자 가구", "지원대상 한부모가족", "차상위계층 가구", "해당 없음", "모름")
CHOICES = {
    "home": ("무주택이에요", "본인 명의 주택이 있어요"),
    "marriage": ("미혼이에요", "기혼이에요", "이혼했어요", "사별했어요"),
    "student": ("재학 중이에요", "학생이 아니에요"),
    "rank": ("1순위", "2순위", "3순위", "순위를 모르겠어요"),
    "priorityGroup": GROUPS,
    "job": ("미취업이에요", "취업 중이에요"),
    "applicantKind": APPLICANT,
    "registryResidencePeriod": RESIDENCY,
    **dict.fromkeys(CAR_OWNERSHIP, CAR_CHOICES),
}
LEGACY_QUESTIONS = {
    "심사 대상 가구는 본인을 포함해 몇 명인가요?": "family",
    "본인 명의로 소유한 주택이 있으신가요?": "home",
    "현재 대학교에 재학 중이거나 입학·복학 예정이신가요?": "student",
}

def question_field(text):
    if not text:
        return None
    return LEGACY_QUESTIONS.get(text)

def normalized(text):
    return re.sub(r"\s+", "", text).rstrip(".!。")

NUMBERS = dict(한=1, 하나=1, 두=2, 둘=2, 세=3, 셋=3, 네=4, 넷=4, 다섯=5, 여섯=6,
               일곱=7, 여덟=8, 아홉=9, 열=10)
ENDING = r"(?:이에요|이예요|이요|예요|에요|입니다|이야|이야요|요)?"
PEOPLE = re.compile(r"(?:(?:본인|저)(?:을|를|도)?포함(?:해|해서)?|총|모두)?"
                    r"(\d{1,3}|" + "|".join(NUMBERS) + r")(?:명|분|인가구)?" + ENDING)
YES = {"네", "예", "응", "맞아요", "그래요", "그렇습니다", "맞습니다"}
NO = {"아니요", "아니오", "아뇨", "아니에요", "아닙니다"}
UNKNOWN = {"모름", "잘몰라요", "몰라요", "잘모르겠어요", "모르겠어요", "모르겠습니다", "순위를모르겠어요",
           "순위를잘모르겠어요", "아직모르겠어요", "확인안했어요", "잘모릅니다", "건너뛰기", "나중에확인",
           "잘모름", "모르겠는데요", "금액을몰라요", "모르겠음", "건너뛸게요",
           "잘모르겠습니다", "나중에확인할게요"}
RANK_UNKNOWN = {"순위를잘모르겠어요","순위를모르겠어요","순위를몰라요","제순위를모르겠어요"}
MAX_WON = 10**14
# Short replies in 원 and 만원 are both common when entering income or assets.
# Zero gives the same amount in both units.
UNITLESS_WON_THRESHOLD = 100_000

def bare_amount(text):
    value = re.sub(ENDING + r"$", "", text.strip().rstrip(".!。")).strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", value):
        return None
    digits = value.replace(",", "")
    if len(digits) > 15:
        return None
    number = int(digits)
    return number if number <= MAX_WON else None

def money_clarification(field, text):
    """Return possible (원, 만원) interpretations, both converted to won."""
    if field in MONEY:
        number = bare_amount(text)
        if number is not None and 0 < number < UNITLESS_WON_THRESHOLD:
            return number, number * 10_000
    return None

def amount(text):
    """Require an explicit unit. Never infer 원 or 만 원 from a bare number."""
    value = re.sub(ENDING + r"$", "", normalized(text))
    if not re.fullmatch(r"(?:[0-9]+(?:,[0-9]{3})*(?:\.\d+)?(?:억원?|천만원?|백만원?|만원?|천원|원))+", value):
        return None
    scales = {"억":10**8, "억원":10**8, "천만":10**7, "천만원":10**7,
              "백만":10**6, "백만원":10**6, "만":10**4, "만원":10**4, "천원":1000, "원":1}
    try:
        parts = re.findall(r"([\d,]+(?:\.\d+)?)([가-힣]+)", value)
        total = sum(Decimal(n.replace(",","")) * scales[u] for n,u in parts)
        if total == total.to_integral_value() and 0 <= total <= MAX_WON:
            return int(total)
    except (InvalidOperation, ValueError, KeyError):
        pass
    return None

def short_reply(text):
    token = normalized(text)
    return (token in YES | NO | UNKNOWN or bool(PEOPLE.fullmatch(token))
            or bool(re.fullmatch(r"[-+]?\d+(?:세|살|순위|명|분|인가구)?"+ENDING, token))
            or amount(token) is not None)

def money_value(text, prompt):
    value = amount(text)
    if value is None and "원 단위" in prompt:
        bare = bare_amount(text)
        if bare is not None and (bare == 0 or bare >= UNITLESS_WON_THRESHOLD):
            value = bare
    return value

CAR_FIELDS = {*CAR_OWNERSHIP, *CAR_OWNERSHIP.values(), "assessmentCar"}

def car_scope_mismatch(field, text, prompt=""):
    if field not in CAR_FIELDS or is_question(text):
        return False
    scope = CAR_OWNERSHIP.get(field) or scoped_money_field(field, prompt)
    token = normalized(text)
    if not scope or not re.search(r"차량|자동차|차(?:가|는|를|없|있)|가액|없|있", token):
        return False
    if re.match(JOINT, token):
        return scope == "ownCar"
    # An individual parent's or applicant's negative answer does not cover everyone.
    if re.match(PARENT, token):
        return True
    return scope == "combinedCar" and bool(re.match(r"(?:저는|제가|제명의|본인|저만|제차)", token))

def car_reply(field, text, prompt):
    scoped = CAR_OWNERSHIP.get(field) or scoped_money_field(field, prompt)
    owned = scoped + "Owned" if scoped else None
    price = CAR_OWNERSHIP.get(field, field)
    token = normalized(text)
    if car_scope_mismatch(field, text, prompt):
        return {}
    if scoped == "combinedCar":
        token = re.sub(r"^" + JOINT + r"(?:은|는|의|이|가)?(?:모두|다)?", "", token)
    elif scoped == "ownCar":
        token = re.sub(r"^(?:저는|제가|제|본인(?:은|의|만)?)", "", token)
    token = re.sub(r"^(?:보유한|소유한|명의(?:의|로)?)", "", token)
    declaration = re.fullmatch(r"(?:(?:차량|자동차|차)(?:이|가|은|는)?)?(없|있)(?:음|어요|습니다|다|어)?", token)
    if declaration or (field in CAR_OWNERSHIP and token in YES | NO):
        has_car = declaration[1] == "있" if declaration else token in YES
        facts = {owned: has_car} if owned else {}
        if not has_car:
            facts[price] = 0
        return facts
    numeric = re.sub(r"^(?:차량|자동차|차)(?:의)?(?:가액|가격)(?:은|는|이)?", "", token)
    value = money_value(numeric, prompt)
    if value is not None and value > 0:
        return {price: value, **({owned: True} if field in CAR_OWNERSHIP else {})}
    return {}

def parse_field(field, text, prompt=""):
    token = normalized(text)
    if field in CAR_FIELDS:
        return car_reply(field, text, prompt)
    if field in ("family", "assessmentFamilySize", "combinedCount"):
        if token in YES or token in NO: return {}
        match = PEOPLE.fullmatch(token)
        if match:
            raw = match[1]
            count = int(raw) if raw.isdecimal() else NUMBERS[raw]
            if 1 <= count <= 30:
                return {field:count}
    elif field == "rank":
        if token in UNKNOWN: return {"rankUnknown":True}
        match = re.fullmatch(r"([1-3])(?:순위)?" + ENDING, token)
        if match: return {"rank":int(match[1])}
    elif field == "priorityGroup":
        if token in UNKNOWN: return {field:"모름"}
        for group in GROUPS:
            if re.fullmatch(normalized(group) + ENDING, token): return {field:group}
        if token in NO | {"없어요","해당없어요","해당없음","해당사항없어요"}: return {field:"해당 없음"}
        if re.fullmatch(r"(?:저는|제가|저희가구는)?(?:생계|의료|주거)급여(?:를)?(?:받고있어요|받아요|수급자"+ENDING+r")",token):
            return {field:"수급자 가구"}
    elif field in ("age","registryAgeAtNotice","registryAgeAtContract"):
        match = re.fullmatch(r"(?:만)?(\d{1,3})(?:세|살)?" + ENDING, token)
        if match and 0 < int(match[1]) < 120: return {field:int(match[1])}
        introduction = compact_profile(text)
        if "age" in introduction: return {field:introduction["age"]}
    elif field == "home":
        if token in YES | NO:
            # Preserve polarity for both '주택이 있으신가요?' and '무주택이신가요?'.
            if "무주택" in prompt or re.search(r"주택.{0,10}없", prompt):
                return {field:"무주택" if token in YES else "주택 보유"}
            return {field:"주택 보유" if token in YES else "무주택"}
        if token in {"없어요", "없습니다", "보유하지않아요"}: return {field:"무주택"}
        if token in {"있어요", "있습니다", "보유하고있어요"}: return {field:"주택 보유"}
    elif field == "marriage":
        if token in YES and "미혼" in prompt and "기혼" not in prompt: return {field:"미혼"}
        if token in YES and "기혼" in prompt and "미혼" not in prompt: return {field:"기혼"}
        if token in {"결혼했어요","결혼했습니다"}: return {field:"기혼"}
        if token in {"결혼한적없어요","결혼한적이없어요"}: return {field:"미혼"}
    elif field == "student" and token in YES | NO:
        return {field:"재학" if token in YES else "해당 없음"}
    elif field == "job":
        if token in {"취업중이에요","취업중입니다","재직중이에요","취업했어요","취업"}: return {field:"취업"}
    elif field in BOOL_FIELDS:
        if token in YES: return {field:True}
        if token in NO: return {field:False}
    elif field in INTAKE_OPTIONS:
        for option in INTAKE_OPTIONS[field]:
            if re.fullmatch(normalized(option) + ENDING, token): return {field:option}
        if field=="residentStatus":
            if token in {"내국인","내국인이에요","재외국민이아니에요"}:
                return {field:"일반 내국인"}
            if token in {"외국인","외국인이에요","외국국적이에요"}: return {field:"외국 국적자"}
        if field=="benefitHolder":
            if token in {"본인이에요","저예요","접니다","저요","저와부모","본인과부모"}: return {field:"본인"}
            if token in {"부모님","부모님이에요","부모님이요","어머니","아버지"}: return {field:"부모"}
        if field=="householdHome":
            if token in YES: return {field:INTAKE_OPTIONS[field][0]}
            if token in NO: return {field:INTAKE_OPTIONS[field][1]}
            if token in {"모두무주택","모두무주택이에요","세대원모두무주택이에요"}: return {field:INTAKE_OPTIONS[field][0]}
    elif field in ("applicantKind","registryResidencePeriod"):
        for value in CHOICES[field]:
            if token==normalized(value): return {field:value}
    elif field in MONEY:
        value = money_value(text, prompt)
        if value is None and token in {"없어요","없습니다","없음"}: value = 0
        if value is not None: return {field:value}
    return {}

def stated_assessment(text):
    """Recognize explicitly stated eligibility facts, with a named scope and unit for money."""
    result={}
    for clause in re.split(r"[,;\n]|[.](?:\s|$)",text):
        value=normalized(clause)
        if not value: continue
        resident=re.fullmatch(r"(?:저는|제가|본인은)?(일반내국인|내국인|주민등록한재외국민거주자|그밖의재외국민|외국국적자|외국인)"+ENDING,value)
        if resident: result.update(parse_field("residentStatus",resident[1]))
        personal=re.fullmatch(r"(저는|제가|본인은|부모님만|부모님은)?(?:생계|의료|주거)급여(?:를)?(?:받고있어요|받아요|수급자"+ENDING+r")",value)
        if personal:
            result["priorityGroup"]="수급자 가구"
            if personal[1]: result["benefitHolder"]="부모" if "부모" in personal[1] else "본인"
        for group in GROUPS[:3]:
            if re.fullmatch(r"(?:저는|제가|저희가구는)?"+normalized(group)+ENDING,value):
                result["priorityGroup"]=group
        count=re.fullmatch(r"(?:본인|저)(?:과|와|[+·])(?:심사대상)?부모(?:님)?(?:를)?(?:합해|포함해|포함|합산)?(?:총)?(\d{1,2})명"+ENDING,value)
        if count and 1<=int(count[1])<=30: result["combinedCount"]=int(count[1])
    joint=r"(?:(?:본인|저)\s*(?:과|와|[+·])\s*(?:심사\s*대상\s*)?부모(?:님)?|부모(?:님)?\s*(?:와|과|[+·])\s*(?:본인|저))"
    scope_pattern=r"(" + joint + r"(?:\s*합산)?|본인|제)"
    label_pattern=r"((?:심사\s*)?월\s*(?:평균\s*)?소득|총\s*자산|자동차\s*가액|차량\s*가액)"
    figure=r"((?:[\d,]+(?:\.\d+)?\s*(?:억\s*원?|천만\s*원?|백만\s*원?|만\s*원?|천\s*원|원)\s*)+|없어요|없습니다|없음)"
    for m in re.finditer(scope_pattern+r"(?:의)?\s*"+label_pattern+r"(?:은|는|이|가)?\s*"+figure,text):
        if re.match(r"\s*(?:이하|이상|기준|한도|보다|미만|초과|이면|이라면|(?:인|일)\s*(?:경우|때))",text[m.end():]): continue
        who,label,raw=m.groups()
        prefix="combined" if "부모" in who else "own"
        metric="Income" if "소득" in label else "Assets" if "자산" in label else "Car"
        value=0 if raw.startswith("없") else amount(raw.strip())
        if metric=="Car" and value==0:
            if not raw.startswith("없"): continue
            result[prefix+"CarOwned"]=False
        if value is not None: result[prefix+metric]=value
    return result

def is_question(text):
    return bool(re.search(r"[?？]|(?:인가요|되나요|있나요|얼마예요|언제예요|되죠|되니|할까요)[.!]?$", text)
                or re.search(r"(?:지도|위치|법령|법적\s*근거|제\s*\d+\s*조|기준|한도|금액|보증금|임대료|월세)"
                             r".{0,45}(?:얼마|어디|(?:알려|보여|찾아|설명해)\s*(?:줘|주세요|줄래))", text))

PARENT = r"(?:부모(?:님)?|아버지|어머니|엄마|아빠)"
SELF = r"(?:본인|저|제)"
JOINT = (r"(?:" + SELF + r"(?:와|과|[+·])(?:심사대상)?부모(?:님)?"
         r"|부모(?:님)?(?:와|과|[+·])" + SELF + r")")
MONTHLY_CORRECTION = re.compile(
    r"(?:(?P<joint>" + JOINT + r")(?:의|를|을)?(?:합산|합계)?|(?P<own>본인|저|제)(?:만|의)?)?"
    r"(?:심사)?월(?:평균)?소득(?:은|는|이|을|를)?(?P<amount>[\d,.억원천백만]+)"
    r"(?:으로|로)?(?:정정|수정)(?:할게요|해요|합니다|해주세요|해줘|이요|요)?[.!]?$"
)

def corrected_monthly_income(field, text, assessment):
    """Correct an explicitly named monthly income, never the current asset/car answer."""
    match = MONTHLY_CORRECTION.fullmatch(normalized(text))
    if not match:
        return {}
    value = amount(match["amount"])
    if value is None:
        return {}
    if match["joint"]:
        target = "combinedIncome"
    elif match["own"]:
        target = "ownIncome"
    elif field == "combinedCount" or (field in MONEY and field.startswith(("combined", "own"))):
        target = "combinedIncome" if field.startswith("combined") else "ownIncome"
    else:
        target = {2: "combinedIncome", 3: "ownIncome"}.get((assessment or {}).get("rank"))
    return {target: value} if target else {}

def scoped_money_field(field, prompt):
    if field not in MONEY:
        return None
    if not field.startswith("assessment"):
        return field
    if "본인" in prompt:
        metric = {"assessmentMonthlyIncome": "Income", "assessmentAssets": "Assets", "assessmentCar": "Car"}[field]
        return ("combined" if "부모" in prompt else "own") + metric
    return None

def money_scope_mismatch(field, text, prompt=""):
    """A partial or differently scoped amount must not answer the current money question."""
    scoped = scoped_money_field(field, prompt)
    if not scoped or is_question(text):
        return False
    combined = scoped.startswith("combined")
    value = normalized(text)
    if not re.search(r"\d", value):
        return False
    # Require a money expression, not an unrelated utterance about a parent.
    if not re.search(r"\d(?:원|만|천|억)|소득|월급|자산|가액|만\d", value):
        return False
    if re.search(JOINT, value):
        return not combined and scoped not in stated_assessment(text)
    if re.search(PARENT, value):
        return True
    return combined and bool(re.match(r"(?:저는|제가|제(?:가|것|명의|월|소득|자산|차)|본인)", value))

def consume(field, prompt, text):
    """Return explicit facts and whether the utterance answers a pending question."""
    if is_question(text) or car_scope_mismatch(field, text, prompt) or money_scope_mismatch(field, text, prompt):
        return {}, False
    token=normalized(text)
    if token in RANK_UNKNOWN:
        return {"rankUnknown":True},True
    if m:=re.fullmatch(r"([1-3])순위"+ENDING,token):
        return {"rank":int(m[1])},True
    if field in FIELDS and token in UNKNOWN:
        if field=="rank": return {"rankUnknown":True},True
        if field=="priorityGroup": return {field:"모름","deferredFields":[field]},True
        return {"deferredFields":[field]},True
    facts = extract(text, location_field="residence" if field=="residence" else "region")
    facts.update(stated_assessment(text))
    direct = parse_field(field, text, prompt) if field else {}
    if field in ("assessmentFamilySize","combinedCount") and direct:
        facts.pop("family", None)
    if field=="householdHome" and direct:
        facts.pop("home",None)
    facts.update(direct)
    return facts, bool(direct or field in facts or scoped_money_field(field, prompt) in facts or CAR_OWNERSHIP.get(field) in facts)

def merge(profile, assessment, facts):
    rank_fields=("assessmentFamilySize","assessmentMonthlyIncome","assessmentAssets","assessmentCar")
    scopes={2:dict(zip(rank_fields,("combinedCount","combinedIncome","combinedAssets","combinedCar"))),
            3:dict(zip(rank_fields[1:],("ownIncome","ownAssets","ownCar")))}
    # Old SQLite sessions kept the last explicitly selected rank's amounts under
    # generic field names. Recover only values whose original scope is known.
    for old,key in scopes.get(assessment.get("rank"),{}).items():
        if old in assessment: assessment.setdefault(key,assessment[old])
    deferred=set(assessment.get("deferredFields",[]))
    if ("rank" in facts and facts["rank"] != assessment.get("rank")) or facts.get("rankUnknown"):
        for key in (*rank_fields,"rank","rankUnknown"):
            assessment.pop(key,None)
            deferred.discard(key)
    if "assessmentFamilySize" in facts and facts["assessmentFamilySize"] != assessment.get("assessmentFamilySize"):
        assessment.pop("assessmentMonthlyIncome", None)
    rank=facts.get("rank",assessment.get("rank"))
    count=facts.get("combinedCount",facts.get("assessmentFamilySize") if rank==2 else None)
    if count is not None and "combinedCount" in assessment and count!=assessment["combinedCount"]:
        for key in ("combinedIncome","combinedAssets","combinedCar","combinedCarOwned"):
            assessment.pop(key,None)
            deferred.discard(key)
        if rank==2:
            for key in rank_fields[1:]:
                assessment.pop(key,None)
                deferred.discard(key)
    if "priorityGroup" in facts and facts["priorityGroup"]!=assessment.get("priorityGroup"):
        for key in ("benefitHolder","sameRegistry","singleParentCertificate"):
            assessment.pop(key,None)
            deferred.discard(key)
    values={k:v for k,v in facts.items() if k!="deferredFields"}
    manual_car = scopes.get(rank, {}).get("assessmentCar")
    if manual_car and "assessmentCar" in values:
        values[manual_car] = values["assessmentCar"]
    for owned, car in CAR_OWNERSHIP.items():
        if values.get(owned) is False:
            values[car] = 0
        elif car in values and values[car] > 0:
            values[owned] = True
        elif values.get(owned) is True and assessment.get(car) == 0:
            assessment.pop(car)
            deferred.discard(car)
            if car == manual_car:
                assessment.pop("assessmentCar", None)
                deferred.discard("assessmentCar")
    # A later explicit answer may contradict an earlier answer about overlapping people.
    for car, other in (("ownCar","combinedCar"), ("combinedCar","ownCar")):
        current = values.get(car+"Owned")
        previous = assessment.get(other+"Owned")
        if previous is None and assessment.get(other, 0) > 0:
            previous = True
        same_people = (count if count is not None else assessment.get("combinedCount")) == 1
        if type(current) is bool and type(previous) is bool and current != previous:
            if same_people or (car=="ownCar" and current) or (car=="combinedCar" and not current):
                assessment.pop(other, None)
                assessment.pop(other+"Owned", None)
                if other == manual_car:
                    assessment.pop("assessmentCar", None)
    deferred.difference_update(values)
    deferred.update(facts.get("deferredFields",[]))
    profile.update({k:v for k,v in values.items() if k not in SCOPED})
    assessment.update({k:v for k,v in values.items() if k in SCOPED})
    for old,key in scopes.get(rank,{}).items():
        if old in values:
            assessment[key]=values[old]
            deferred.discard(key)
        elif key in assessment:
            assessment[old]=assessment[key]
    if deferred:
        assessment["deferredFields"]=sorted(deferred)
    else:
        assessment.pop("deferredFields",None)
