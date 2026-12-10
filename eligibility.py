"""Short, evidence-scoped explanations for an applicant's next conversation turn."""
import re
from profile import CAR_CHOICES


def packed(text):
    return re.sub(r"\s+", "", text)


def whole_number(profile, field):
    value=profile.get(field)
    return value if type(value) is int and value>=0 else None


def vehicle_status(profile, prefix, rank, manual):
    """Read known value and ownership only for the people in this assessment."""
    key = prefix + "Car"
    value = whole_number(profile, key)
    if value is None and manual and profile.get("rank") in (None, rank):
        value = whole_number(profile, "assessmentCar")
    owned = profile.get(key + "Owned")
    if type(owned) is not bool:
        owned = None
    other = "ownCar" if prefix == "combined" else "combinedCar"
    other_owned = profile.get(other + "Owned")
    count = whole_number(profile, "combinedCount")
    if count is None and manual and rank == 2:
        count = whole_number(profile, "assessmentFamilySize")
    if count == 1:
        if owned is None and type(other_owned) is bool:
            owned = other_owned
        if value is None and owned is not False:
            other_value = whole_number(profile, other)
            if other_value != 0 or owned is not True:
                value = other_value
    elif owned is None:
        if prefix == "own" and other_owned is False:
            owned = False
        if prefix == "combined" and other_owned is True:
            owned = True
    return owned, 0 if value is None and owned is False else value


def vehicle_question(prefix):
    if prefix == "combined":
        return "본인이나 심사 대상 부모님 명의의 차량이 한 대라도 있나요?"
    return "본인 명의로 보유한 차량이 있나요?"


def manual_value(profile, scoped, old_key, rank):
    value = whole_number(profile, scoped)
    if value is None and profile.get("rank") in (None, rank):
        value = whole_number(profile, old_key)
    return value


def answer(text, page=None, field=None, question=None, choices=()):
    return {"text":"\n".join(text), "decision":"확인필요", "followUp":question,
            "nextField":field, "choices":list(choices), "sources":[page.citation()] if page else [],
            "modelCalls":0}


def youth_rules(page):
    # The general youth, student and job-seeker routes must belong to the same
    # initial eligibility section. A renewal example or a scoring table cannot
    # establish an application requirement.
    common=[]
    collecting=False
    for row in page.records:
        if row.text.startswith("■"):
            collecting=packed(row.text)=="■입주자격"
        elif collecting and not row.cells:
            common.append(row)
    base=next((r for r in common if "공고일" in r.text and "무주택자인미혼청년" in packed(r.text)),None)
    if not base or "소득및자산기준" not in packed(base.text): return None
    age=student=job=None
    alternate=False
    for row in common:
        s=packed(row.text)
        if m:=re.search(r"^[-•]?[①-⑳](\d+)세이상(\d+)세이하인사람",s):
            age=tuple(map(int,m.groups()))
        if re.search(r"^[-•]?[①-⑳]대학교재학생\(입학[·ㆍ]복학예정자포함\)",s):
            student=True
        if m:=re.search(r"^[-•]?[①-⑳]취업준비생.*졸업[·ㆍ]중퇴후(\d+)년이내.*미취업",s):
            job=int(m[1])
        if re.search(r"[①-⑳]에해당되지않는사람만[①-⑳]또는[①-⑳]으로신청",s):
            alternate=True
    if not (age and student and job and alternate): return None

    ranks={}
    groups={}
    for row in page.records:
        if not row.cells or not (rank_match:=re.fullmatch(r"(\d+)순위",packed(row.cells[0]))): continue
        rank=int(rank_match[1])
        columns=dict(zip(map(packed,row.heads),row.cells))
        if rank not in (1,2,3): continue
        if ("자격요건" in columns and len(row.cells)>=3 and
                row.cells[1] in ("수급자 가구","지원대상 한부모가족","차상위계층 가구")):
            groups.setdefault(rank,{})[row.cells[1].strip()]=columns["자격요건"]
        income=packed(columns.get("소득기준",""))
        assets=packed(columns.get("자산기준",""))
        if "수급자등자격확인" in income and "수급자등자격확인" in assets:
            ranks[rank]={"type":"status"}
            continue
        if re.search(r"본인과부모의월평균소득",income): scope="본인과 부모"
        elif re.search(r"본인의월평균소득",income): scope="본인"
        else: continue
        if "이하" not in income: continue
        limits={int(n):int(v.replace(",","")) for n,v in re.findall(r"\((\d+)인(?:가구)?\)([\d,]+)원",income)}
        values={}
        for name,digits,unit in re.findall(r"(총자산|자동차)([\d,]+)(만원|원)이하",assets):
            count=int(digits.replace(",",""))
            values[name]=(count*(10000 if unit=="만원" else 1),f"{count:,}"+("만 원" if unit=="만원" else "원"))
        if limits and set(values)=={"총자산","자동차"}:
            ranks[rank]={"type":"income","scope":scope,"limits":limits,"assets":values}
    if not ranks: return None
    parents_may_own=any("부모가주택을소유한경우에도신청가능" in packed(r.text) for r in common)
    resident_rule=any("외국인은신청불가" in packed(r.text) and
                      "재외국민거주자(재외국민주민등록신고자)에한하여신청가능" in packed(r.text) for r in common)
    return dict(age=age,graduateYears=job,ranks=ranks,groups=groups,parentsMayOwn=parents_may_own,
                residentRule=resident_rule)


def rank_overview(rules, ranks=None):
    lines=[]
    for rank,rule in sorted(rules["ranks"].items()):
        if ranks is not None and rank not in ranks: continue
        if rule["type"]=="status":
            names=rules["groups"].get(rank,{})
            if names: lines.append(f"{rank}순위는 "+"·".join(names))
        else:
            scope=rule["scope"]
            subject=scope+"의"
            lines.append(f"{rank}순위는 {subject} 소득·자산")
    if not lines: return ""
    return ", ".join(lines)+"을 확인해요." if lines[-1].endswith("자산") else " / ".join(lines)


def financial_step(page, rules, profile, rank, text):
    rule=rules["ranks"][rank]
    scope=rule["scope"]
    limits=rule["limits"]
    prefix="own" if scope=="본인" else "combined"
    household=manual_value(profile,"combinedCount","assessmentFamilySize",rank)
    if scope=="본인" and len(limits)==1:
        household=next(iter(limits))
    if household is None:
        text.append(f"{rank}순위는 {scope}의 소득·자산을 함께 봐요. 소득 한도는 심사 인원에 따라 달라요.")
        return answer(text,page,"assessmentFamilySize","본인과 심사 대상 부모를 합하면 몇 명인가요?",tuple(f"{size}명" for size in sorted(limits)))
    if household not in limits:
        text.append(f"공고 표에서 {scope} {household}인에 적용할 소득 한도를 확인하지 못했어요.")
        return answer(text,page)
    limit=limits[household]
    assets=rule["assets"]
    text.append(f"{rank}순위는 {scope}의 월평균소득이 {household}인 기준 {limit:,}원 이하여야 해요. "
                f"총자산 한도는 {assets['총자산'][1]}, 자동차가액 한도는 {assets['자동차'][1]}이에요.")
    fields=[("assessmentMonthlyIncome","심사 월평균소득",limit),
            ("assessmentAssets","총자산",assets["총자산"][0]),("assessmentCar","자동차가액",assets["자동차"][0])]
    checked=[]
    for field,name,ceiling in fields:
        suffix={"assessmentMonthlyIncome":"Income","assessmentAssets":"Assets","assessmentCar":"Car"}[field]
        value=manual_value(profile,prefix+suffix,field,rank)
        if field=="assessmentCar":
            owned,value=vehicle_status(profile,prefix,rank,True)
            ownership=prefix+"CarOwned"
            deferred=profile.get("deferredFields") or ()
            if value is None and (ownership in deferred or field in deferred or prefix+"Car" in deferred):
                text.append(f"{scope}의 차량 조건은 아직 확인되지 않았어요.")
                return answer(text,page)
            if value is None and owned is None:
                return answer(text,page,ownership,vehicle_question(prefix),CAR_CHOICES)
        if value is None:
            if checked:
                text.append(f"입력하신 {checked[-1]}은 이 한도 이내예요.")
            elif field=="assessmentMonthlyIncome" and whole_number(profile,"income") is not None:
                text.append(f"말씀하신 연봉 {profile['income']:,}만 원만으로 심사 월평균소득을 확정하기는 어려워요.")
            return answer(text,page,field,f"공고 기준으로 계산한 {scope}의 {name}을 원 단위로 알려주시겠어요?")
        if value>ceiling:
            text.append(f"입력하신 {name} {value:,}원은 이 순위의 표 기준을 넘어요. 산정 대상과 금액을 다시 확인해 주세요.")
            return answer(text,page)
        checked.append(f"{name} {value:,}원")
    text.append("입력한 금액들은 이 순위의 표 기준 이내예요. 공고일 기준 자격과 증빙 확인이 남아 있어요.")
    return answer(text,page)

def rank_answer(page,rules,ranks,profile):
    requested=[r for r in ranks if r in rules["ranks"]]
    if requested!=ranks: return None
    if len(ranks)==1 and rules["ranks"][ranks[0]]["type"]=="income":
        rank=ranks[0]
        rule=rules["ranks"][rank]
        if rule["scope"]=="본인" or manual_value(profile,"combinedCount","assessmentFamilySize",rank) is not None:
            return financial_step(page,rules,profile,rank,[])
    text=[]
    for rank in ranks:
        rule=rules["ranks"][rank]
        if rule["type"]=="status":
            text.append(f"{rank}순위는 "+", ".join(rules["groups"].get(rank,{}))+" 자격을 확인해요.")
            continue
        amounts=", ".join(f"{size}인 {value:,}원" for size,value in sorted(rule["limits"].items()))
        text.append(f"{rank}순위는 {rule['scope']}의 월평균소득을 봐요. 소득 한도는 {amounts}이에요. "
                    f"총자산은 {rule['assets']['총자산'][1]}, 자동차가액은 {rule['assets']['자동차'][1]} 이하여야 해요.")
    if len(ranks)==1:
        rank=ranks[0]
        rule=rules["ranks"][rank]
        if rule["type"]=="status":
            return answer(text,page,"priorityGroup","어느 자격에 해당하시나요?",tuple(rules["groups"].get(rank,{}))+("해당 없음","모름"))
        return answer(text,page,"assessmentFamilySize","본인과 심사 대상 부모를 합하면 몇 명인가요?",
                      tuple(f"{size}명" for size in sorted(rule["limits"])))
    return answer(text,page)


def calculation_guidance(page, candidates):
    """Use the calculation section immediately following the eligibility table."""
    for other in candidates:
        if (other.target, other.attachment, other.page) != (page.target, page.attachment, page.page + 1):
            continue
        section = []
        reading = False
        for row in other.records:
            line = packed(row.text)
            if line.startswith("■"):
                reading = line == "■소득·자산산정방법"
            elif reading:
                section.append(line)
        guidance = {}
        if any("소득=근로소득+사업소득+재산소득+기타소득" in line for line in section):
            guidance["월평균소득"] = "근로소득 외에 사업·재산·기타소득도 포함해요."
        if any("총자산가액=부동산가액+자동차가액+금융자산가액+기타자산가액-부채" in line for line in section):
            guidance["총자산"] = "부동산·자동차·금융자산·기타자산을 합하고 부채를 뺀 금액이에요."
        if any("검증대상가구원이보유하고있는자동차중가장높은차량가액기준" in line for line in section):
            guidance["자동차가액"] = "심사 대상자가 보유한 차 중 가장 높은 한 대의 가액을 확인해요."
        if guidance:
            return other, guidance
    return None, {}


class YouthIntake:
    """Build one question from the selected notice and the facts already supplied."""

    def __init__(self, page, rules, profile, candidates):
        self.page = page
        self.rules = rules
        self.profile = profile
        self.deferred = set(profile.get("deferredFields") or ())
        self.lines = []
        self.missing = []
        self.pending = None
        self.calculation_page, self.calculation_notes = calculation_guidance(page, candidates)
        self.cite_calculation = False

    def ask(self, field, label, prompt, choices=()):
        if field in self.deferred:
            self.missing.append(label)
            return False
        options = tuple(choices)
        if "모름" not in options and "모르겠어요" not in options:
            options += ("모르겠어요",)
        self.pending = (field, prompt, options)
        return True

    def response(self):
        if self.pending:
            if self.missing:
                self.lines.append("미확인으로 둔 항목 · " + self.missing[-1])
            result = answer(self.lines, self.page, *self.pending)
        else:
            if self.missing:
                self.lines.append("미확인 항목 · " + ", ".join(dict.fromkeys(self.missing)))
            result = answer(self.lines, self.page)
        if self.cite_calculation:
            result["sources"].append(self.calculation_page.citation())
        return result

    def common(self):
        p = self.profile
        age = whole_number(p, "age")
        low, high = self.rules["age"]
        if self.rules.get("residentRule") and p.get("residentStatus") in ("그 밖의 재외국민", "외국 국적자"):
            self.lines.append("이 공고는 외국인은 신청할 수 없고, 재외국민은 주민등록신고한 거주자만 신청할 수 있어요.")
            return False
        if p.get("home") == "주택 보유":
            self.lines.append("신청자 본인이 공고일에 무주택이어야 해요. 소유하신 주택이 공고의 주택 소유 판정기준에 해당하는지 확인해 주세요.")
            return False
        if p.get("marriage") and p["marriage"] != "미혼":
            self.lines.append(f"이 공고의 공통 요건은 미혼이에요. 말씀하신 혼인 상태({p['marriage']})가 이 기준에 해당하는지 확인이 필요해요.")
            return False
        if age is not None and low <= age <= high:
            self.lines.append(f"공고일 기준 {age}세라면 {low}~{high}세 청년 연령 요건에 해당해요.")
        elif age is not None:
            years = self.rules["graduateYears"]
            self.lines.append(f"공고일 기준 {age}세라면 대학 재학생(입학·복학 예정 포함)이나 고교·대학 졸업·중퇴 후 {years}년 이내 미취업자 경로를 살펴봐요.")
            student = p.get("student")
            if not student and self.ask("student", "대학 재학·입학·복학 예정 여부", "대학교 재학 중이거나 입학·복학 예정이신가요?", ("재학 중이에요", "학생이 아니에요")):
                return False
            if student != "재학":
                if not p.get("job") and self.ask("job", "취업 상태", "공고일 기준 취업 상태는 어떻게 되시나요?", ("미취업이에요", "취업 중이에요")):
                    return False
                recent = p.get("recentGraduate")
                if p.get("job") != "취업" and recent is None and self.ask("recentGraduate", "졸업·중퇴 시점", f"공고일 기준 고등학교나 대학교를 졸업·중퇴한 지 {years}년 이내인가요?", ("예", "아니요")):
                    return False
                if p.get("job") == "미취업" and recent is True:
                    self.lines.append("알려주신 취업 상태와 졸업·중퇴 시점은 취업준비생 요건에 해당해요.")
                    if "대학 재학·입학·복학 예정 여부" in self.missing:
                        self.missing.remove("대학 재학·입학·복학 예정 여부")
                elif student == "해당 없음" and (p.get("job") == "취업" or recent is False):
                    self.lines.append("입력한 내용에서는 청년 연령·대학생·취업준비생 요건에 해당하는 경로를 찾지 못했어요.")
                    return False
        if p.get("home") == "무주택" and p.get("marriage") == "미혼":
            self.lines.append("미혼이고 본인은 무주택이라고 알려주셨어요.")
        elif p.get("home") == "무주택":
            self.lines.append("본인은 무주택이라고 알려주셨어요.")
        elif not p.get("home"):
            self.lines.append("공고일 기준 신청자 본인의 무주택 여부를 확인해요.")
            if self.ask("home", "본인 무주택 여부", "본인 명의로 소유한 주택이 있으신가요?", ("무주택이에요", "본인 명의 주택이 있어요")):
                return False
        if not p.get("marriage") and self.ask("marriage", "혼인 상태", "공고일 기준 혼인 상태는 어떻게 되시나요?", ("미혼", "기혼", "이혼", "사별")):
            return False
        if age is None and self.ask("age", "공고일 만 나이와 적용 대상", "공고일 기준 만 나이가 어떻게 되시나요?"):
            return False
        return True

    def priority(self, rank):
        groups = self.rules["groups"].get(rank, {})
        if not groups:
            self.missing.append(f"{rank}순위 복지 자격 유형")
            return False
        selected = self.profile.get("priorityGroup")
        if selected == "모름" or (not selected and "priorityGroup" in self.deferred):
            self.missing.append(f"{rank}순위 복지 자격")
            return False
        if not selected:
            labels = list(groups)
            benefit = packed(groups.get("수급자 가구", ""))
            if "생계·의료·주거급여" in benefit:
                labels = ["생계·의료·주거급여 수급 가구" if key == "수급자 가구" else key for key in groups]
            self.lines.append(f"{rank}순위는 복지 자격을 확인해요.")
            question = ", ".join(labels) + " 중 해당하는 항목이 있나요?"
            self.ask("priorityGroup", f"{rank}순위 복지 자격", question, (*groups, "해당 없음", "모름"))
            return False
        if selected == "해당 없음":
            self.lines.append(f"{rank}순위 복지 자격에는 해당하지 않는다고 알려주셨어요.")
            return False
        detail = packed(groups.get(selected, ""))
        if "본인이름으로한부모가족증명서" in detail:
            cert = self.profile.get("singleParentCertificate")
            if cert is None:
                self.ask("singleParentCertificate", "본인 명의 한부모가족 증명서", "본인 이름으로 지원대상 한부모가족 증명서를 발급받을 수 있나요?", ("예", "아니요"))
                return False
            if not cert:
                self.lines.append("지원대상 한부모가족 경로에는 본인 이름으로 발급되는 증명서가 필요해요.")
                self.missing.append(f"다른 {rank}순위 복지 자격")
                return False
        elif "부모와동일주민등록표" in detail:
            holder = self.profile.get("benefitHolder")
            if holder not in ("본인", "부모"):
                self.ask("benefitHolder", f"{selected} 자격 보유자", f"{selected} 자격이 본인에게 있나요, 부모님에게만 있나요?", ("본인", "부모"))
                return False
            if holder == "부모":
                age = whole_number(self.profile, "age")
                exception = re.search(r"(\d+)세미만.*?분리거주시에도신청가능", detail)
                young = exception and age is not None and age < int(exception[1])
                if young:
                    self.lines.append(f"부모님 자격은 {exception[1]}세 미만이면 따로 거주해도 인정하는 예외가 있어요.")
                else:
                    same = self.profile.get("sameRegistry")
                    if same is None:
                        self.ask("sameRegistry", "자격이 있는 부모와 동일 주민등록표 등재 여부", "그 자격이 있는 부모님과 공고일에 같은 주민등록표에 올라 있었나요?", ("예", "아니요"))
                        return False
                    if not same:
                        if exception and age is None:
                            self.lines.append("부모님과 따로 사는 경우에는 공고일 나이에 따라 예외를 적용할 수 있어요.")
                            self.missing.append(f"부모 분리거주 예외의 {exception[1]}세 미만 여부")
                        else:
                            self.lines.append("말씀하신 부모님 자격은 공고일에 같은 주민등록표에 있어야 한다는 조건에 맞지 않아요.")
                        self.missing.append(f"다른 {rank}순위 복지 자격")
                        return False
        else:
            self.missing.append(f"{rank}순위 {selected} 세부 요건")
            return False
        self.lines.append(f"입력하신 {selected} 조건은 {rank}순위의 복지 자격에 해당해요.")
        return True

    def financial(self, rank, rule, manual):
        parent_scope = rule["scope"] == "본인과 부모"
        prefix = "combined" if parent_scope else "own"
        scope = "본인과 심사 대상 부모" if parent_scope else "본인"
        count_key = "assessmentFamilySize" if manual else "combinedCount"
        count = (manual_value(self.profile, "combinedCount", count_key, rank) if manual else whole_number(self.profile, count_key)) if parent_scope else 1
        limits = rule["limits"]
        limit = limits.get(count)
        fields = [("Income", "assessmentMonthlyIncome", "월평균소득", limit),
                  ("Assets", "assessmentAssets", "총자산", rule["assets"]["총자산"][0]),
                  ("Car", "assessmentCar", "자동차가액", rule["assets"]["자동차"][0])]
        values = []
        car_owned, car_value = vehicle_status(self.profile, prefix, rank, manual)
        for suffix, old_key, label, ceiling in fields:
            field = old_key if manual else prefix + suffix
            value = manual_value(self.profile,prefix+suffix,field,rank) if manual else whole_number(self.profile,field)
            if suffix == "Car":
                value = car_value
            elif not manual and value is None and whole_number(self.profile, "combinedCount") == 1:
                other = "own" if parent_scope else "combined"
                value = whole_number(self.profile, other + suffix)
            if value is not None and ceiling is not None and value > ceiling:
                self.lines.append(f"{rank}순위의 {scope} {label} {value:,}원은 한도 {ceiling:,}원을 넘어요.")
                return False
            values.append((field, label, value, ceiling))
        if parent_scope and count is None:
            if self.ask(count_key, f"{rank}순위 심사 인원", "본인과 심사 대상 부모를 합하면 몇 명인가요?", tuple(f"{n}명" for n in sorted(limits))):
                self.lines.append(f"{rank}순위는 함께 심사하는 인원에 따라 소득 한도가 달라요.")
                return False
        if count is not None and limit is None:
            self.missing.append(f"{rank}순위 {count}인 소득 한도")
        for field, label, value, ceiling in values:
            if label == "자동차가액" and value is None and car_owned is None:
                other = "ownCarOwned" if parent_scope else "combinedCarOwned"
                if whole_number(self.profile, "combinedCount")==1 and other in self.deferred:
                    self.missing.append(f"{rank}순위 {scope} 차량 보유 여부")
                    continue
                if self.ask(prefix+"CarOwned", f"{rank}순위 {scope} 차량 보유 여부", vehicle_question(prefix), CAR_CHOICES):
                    return False
                continue
            if value is None and self.ask(field, f"{rank}순위 {scope} {label}", f"공고 기준 {scope}의 {label}을 원 단위로 알려주시겠어요?"):
                if ceiling is not None:
                    size = f" {count}인 기준" if label == "월평균소득" else ""
                    self.lines.append(f"{rank}순위 {label} 한도는{size} {ceiling:,}원이에요.")
                if label == "월평균소득" and self.profile.get("income") is not None:
                    self.lines.append("연봉만으로는 공고에서 심사하는 월평균소득을 확정하기 어려워요.")
                if label in self.calculation_notes:
                    self.lines.append(self.calculation_notes[label])
                    self.cite_calculation = True
                return False
        if limit is not None and all(value is not None for _, _, value, _ in values):
            self.lines.append(f"{rank}순위는 입력하신 {scope}의 월평균소득·총자산·자동차가액이 모두 공고 기준 이내예요.")
            return True
        return False

    def run(self):
        if not self.common():
            return self.response()
        manual = whole_number(self.profile, "rank")
        ranks = self.rules["ranks"]
        for rank in ([manual] if manual in ranks else sorted(ranks)):
            rule = ranks[rank]
            if rule["type"] == "status":
                matches = self.priority(rank)
            else:
                matches = self.financial(rank, rule, manual == rank)
            if self.pending:
                return self.response()
            if matches:
                break
        if self.rules.get("residentRule") and not self.profile.get("residentStatus"):
            self.lines.append("재외국민은 주민등록신고한 거주자에 한해 신청할 수 있어요.")
            self.ask("residentStatus", "국적·재외국민 주민등록 여부", "공고일 기준으로 어떤 경우에 해당하시나요?",
                     ("일반 내국인", "주민등록한 재외국민 거주자", "그 밖의 재외국민", "외국 국적자"))
        elif self.rules.get("residentRule") and self.profile.get("residentStatus") in ("일반 내국인", "주민등록한 재외국민 거주자"):
            self.lines.append("말씀하신 국적·등록 유형은 공고의 신청 범위에 해당해요.")
        if not self.pending:
            self.lines.append("최종 신청 자격은 공고일 기준 사실과 증빙으로 확인해 주세요.")
        return self.response()


def youth_brief(page, rules, profile, candidates=()):
    return YouthIntake(page, rules, profile, candidates).run()


def brief(c,nid,profile,candidates):
    """Read only candidate pages whose originals and text have been verified."""
    from decision import APPLICANT, RESIDENCY, assess, route_section
    group_page=heading_page=single_page=None
    group_text=""
    for page in candidates:
        if rules:=youth_rules(page):
            return youth_brief(page,rules,profile,candidates)
        if section:=route_section(page):
            age_limit,clauses=section
            evidence={r.key:(r.text,page) for r in clauses}
            check=assess(c,nid,evidence,profile,"개인 신청 자격")
            if check["refs"]:
                text=[f"개인 신청자는 계약일 기준 등본상 국내에 거주하는 만 {age_limit}세 이상 성년자여야 해요. "
                      "공고일부터 입주할 때까지 신청 자격을 유지해야 해요."]
                field=None
                choices=()
                question=check["followUp"]
                if question:
                    if "개인" in question: field,choices="applicantKind",APPLICANT
                    elif "나이" in question: field="registryAgeAtNotice"
                    elif "거주" in question: field,choices="registryResidencePeriod",RESIDENCY
                result=answer(text,page,field,question,choices)
                result.update(decision=check["decision"],scope=check["scope"])
                return result
        for row in page.records:
            if row.cells: continue
            s=packed(row.text).lstrip("■•-")
            if re.fullmatch(r"(?:\d+[.)]?)?(?:신청자격|입주자격)(?:및선정방법)?",s) and heading_page is None:
                heading_page=page
            if not re.match(r"(?:신청자격[:：])?(?:입주자)?(?:모집)?공고일",s) or "현재" not in s:
                continue
            if re.search(r"무주택세대구성원(?:으로서|요건|$)",s) and not re.search(r"재계약|갱신|배점|예시",s):
                if group_page is None or (page.attachment,page.page)<(group_page.attachment,group_page.page):
                    group_page,group_text=page,s
            if re.search(r"무주택자(?:로서|인미혼청년)",s) and single_page is None:
                single_page=page
    if single_page:
        text=["공고일 기준으로 신청자 본인이 무주택인지 확인하는 유형이 있어요. "
              "나머지 요건은 신청할 공급 유형에 따라 달라요."]
        if not profile.get("home") and "home" not in profile.get("deferredFields",()):
            return answer(text,single_page,"home","본인 명의로 소유한 주택이 있으신가요?",("무주택이에요","본인 명의 주택이 있어요","모르겠어요"))
        if profile.get("home"):
            text.append("본인은 "+str(profile["home"])+"이라고 알려주셨어요.")
        else:
            text.append("신청자 본인의 공고일 주택 보유 여부는 아직 미확인이에요.")
        text.append("다음으로 신청하려는 공급 유형의 자격표를 확인해야 해요.")
        return answer(text,single_page)
    if group_page:
        text=["공고의 무주택세대구성원 요건은 공고일 기준으로 신청자와 심사 대상 세대원이 소유한 주택을 함께 확인해요."]
        if "소득" in group_text and "자산" in group_text:
            text.append("소득과 자산도 심사 대상이에요.")
        deferred=profile.get("deferredFields",())
        if not profile.get("home") and "home" not in deferred:
            return answer(text,group_page,"home","본인 명의로 소유한 주택이 있으신가요?",("무주택이에요","본인 명의 주택이 있어요","모르겠어요"))
        if profile.get("home")=="주택 보유":
            text.append("본인 명의 주택이 있다고 알려주셨어요. 공고일 기준 주택 소유 판정과 해당 공고의 예외 조건을 확인해야 해요.")
            return answer(text,group_page)
        if not profile.get("householdHome") and "householdHome" not in deferred:
            return answer(text,group_page,"householdHome","본인을 포함해 공고일에 심사 대상 세대원 모두 무주택인가요?",
                          ("세대원 모두 무주택","주택을 소유한 세대원 있음","모르겠어요"))
        if profile.get("householdHome"):
            text.append("세대의 주택 보유 여부 · "+profile["householdHome"])
        else:
            text.append("심사 대상 세대의 주택 보유 여부는 아직 미확인이에요.")
        if not profile.get("home"): text.append("본인의 공고일 주택 보유 여부도 확인해야 해요.")
        text.append("공급 유형별 요건은 해당 공고의 자격표를 별도로 확인해야 해요.")
        return answer(text,group_page)
    result=answer(["현재 확인한 조건만으로는 신청 자격을 판단하기 어려워요. "
                   "공고문의 신청 자격에서 원하는 공급 유형에 해당하는 요건을 확인해 주세요."],heading_page)
    if not heading_page and candidates:
        original=candidates[0]
        result["sources"]=[dict(label=c.notices[nid]["title"]+" 원문",url=original.url.split("#")[0],
                                page=None,attachment=original.attachment)]
    return result
