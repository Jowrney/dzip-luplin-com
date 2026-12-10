"""Parse a short reply in the context of the question actually shown to the applicant."""
import re
from decimal import Decimal, InvalidOperation

from profile import extract
from decision import APPLICANT, RESIDENCY

# These answers depend on the selected notice and income assessment group.
SCOPED = {"rank", "rankUnknown", "priorityGroup", "assessmentFamilySize",
          "assessmentMonthlyIncome", "assessmentAssets", "assessmentCar"}
MONEY = {"assessmentMonthlyIncome", "assessmentAssets", "assessmentCar"}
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
           "순위를잘모르겠어요", "아직모르겠어요", "확인안했어요", "잘모릅니다"}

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
        if total == total.to_integral_value() and 0 <= total <= 10**14:
            return int(total)
    except (InvalidOperation, ValueError, KeyError):
        pass
    return None

def short_reply(text):
    token = normalized(text)
    return (token in YES | NO | UNKNOWN or bool(PEOPLE.fullmatch(token))
            or bool(re.fullmatch(r"[-+]?\d+(?:세|살|순위|명|분|인가구)?"+ENDING, token))
            or amount(token) is not None)

def parse_field(field, text, prompt=""):
    token = normalized(text)
    if field in ("family", "assessmentFamilySize"):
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
    elif field in ("age","registryAgeAtNotice","registryAgeAtContract"):
        match = re.fullmatch(r"(?:만)?(\d{1,3})(?:세|살)?" + ENDING, token)
        if match and 0 < int(match[1]) < 120: return {field:int(match[1])}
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
    elif field in ("applicantKind","registryResidencePeriod"):
        for value in CHOICES[field]:
            if token==normalized(value): return {field:value}
    elif field in MONEY:
        value = amount(text)
        if value is None and "원 단위" in prompt and re.fullmatch(r"\d+(?:,\d{3})*",token):
            digits=token.replace(",","")
            if len(digits)<=15 and int(digits)<=10**14: value=int(digits)
        if value is None and token in {"없어요","없습니다","없음"}: value = 0
        if value is not None: return {field:value}
    return {}

def consume(field, prompt, text):
    """Return explicit facts and whether the utterance answers a pending question."""
    if re.search(r"\?|(?:인가요|되나요|있나요|얼마예요|언제예요|되죠|되니|할까요)[.!]?$", text):
        return {}, False
    facts = extract(text)
    direct = parse_field(field, text, prompt) if field else {}
    if field == "assessmentFamilySize" and direct:
        facts.pop("family", None)
    facts.update(direct)
    return facts, bool(direct or (field and field in facts))

def merge(profile, assessment, facts):
    if ("rank" in facts and facts["rank"] != assessment.get("rank")) or facts.get("rankUnknown"):
        assessment.clear()
    if "assessmentFamilySize" in facts and facts["assessmentFamilySize"] != assessment.get("assessmentFamilySize"):
        assessment.pop("assessmentMonthlyIncome", None)
    profile.update({k:v for k,v in facts.items() if k not in SCOPED})
    assessment.update({k:v for k,v in facts.items() if k in SCOPED})
