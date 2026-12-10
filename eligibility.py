"""Short, evidence-scoped explanations for an applicant's next conversation turn."""
import re


def packed(text):
    return re.sub(r"\s+", "", text)


def whole_number(profile, field):
    value=profile.get(field)
    return value if type(value) is int and value>=0 else None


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
    return dict(age=age,graduateYears=job,ranks=ranks,groups=groups,parentsMayOwn=parents_may_own)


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
    household=whole_number(profile,"assessmentFamilySize")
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
        value=whole_number(profile,field)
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
        if rule["scope"]=="본인" or whole_number(profile,"assessmentFamilySize") is not None:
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


def youth_brief(page,rules,profile):
    low,high=rules["age"]
    age=whole_number(profile,"age")
    marriage=profile.get("marriage")
    home=profile.get("home")
    text=[]
    if age is not None and not low<=age<=high:
        years=rules["graduateYears"]
        text.append(f"공고일 기준 {age}세라면 {low}~{high}세 연령 요건을 벗어나요. 대학 재학생(입학·복학 예정 포함)이나 "
                    f"고교·대학 등을 졸업·중퇴한 지 {years}년 이내인 미취업자는 각각 대학생·취업준비생 자격을 확인할 수 있어요.")
        if "student" not in profile:
            return answer(text,page,"student","대학교 재학 중이거나 입학·복학 예정이신가요?",("재학 중이에요","학생이 아니에요"))
        if profile["student"]=="해당 없음":
            if not profile.get("job"):
                return answer(text,page,"job","공고일 기준 취업 상태는 어떻게 되시나요?",("미취업이에요","취업 중이에요"))
            if profile["job"]!="미취업":
                text.append("재학과 미취업 요건에 해당하지 않는다고 알려주셨어요.")
                return answer(text,page)
            text.append(f"미취업이라고 알려주셨어요. 졸업·중퇴 후 {years}년 이내인지 증빙도 필요해요.")
    elif age is not None:
        text.append(f"공고일 기준 {age}세라면 {low}~{high}세 청년 연령 요건에 해당해요.")
    else:
        text.append(f"청년 연령 경로는 공고일 기준 {low}~{high}세예요. 나이에 따라 대학생·취업준비생 경로도 있어요.")

    if home=="주택 보유":
        text.append("이 공고는 신청자 본인이 무주택이어야 해요. 말씀하신 주택의 공고일 기준 소유 판정을 확인해야 해요.")
        return answer(text,page)
    if marriage and marriage!="미혼":
        text.append(f"이 공고는 공고일 기준 미혼 청년을 모집해요. 말씀하신 혼인 상태({marriage})가 이 기준에 해당하는지 확인이 필요해요.")
        return answer(text,page)
    if home=="무주택" and marriage=="미혼":
        text.append("미혼이고 본인은 무주택이라고 알려주셨어요.")
    elif marriage=="미혼":
        text.append("미혼이라고 알려주셨어요. 이 공고는 본인 무주택도 확인해요.")
    elif home=="무주택":
        text.append("본인 무주택으로 알려주셨어요. 공고일에 미혼이어야 해요.")
    else:
        text.append("공고일에 미혼이고 신청자 본인이 무주택이어야 해요.")
    if home!="무주택":
        return answer(text,page,"home","본인 명의로 소유한 주택이 있으신가요?",("무주택이에요","본인 명의 주택이 있어요"))
    if marriage!="미혼":
        return answer(text,page,"marriage","공고일 기준 혼인 상태는 어떻게 되시나요?",("미혼","기혼","이혼","사별"))
    if age is None:
        return answer(text,page,"age","공고일 기준 만 나이가 어떻게 되시나요?")

    rank=whole_number(profile,"rank")
    family=whole_number(profile,"family")
    if family and rank is None: text.append(f"알려주신 {family}인 가구만으로는 신청 순위가 정해지지 않아요.")
    if rank in rules["ranks"] and rules["ranks"][rank]["type"]=="income":
        return financial_step(page,rules,profile,rank,text)
    groups={label:(r,details) for r,options in rules["groups"].items() for label,details in options.items()}
    selected=profile.get("priorityGroup")
    if selected in groups and (rank is None or rank==groups[selected][0]):
        r,detail=groups[selected]
        text.append(f"{r}순위의 {selected} 경로를 확인할 수 있어요.")
        if "본인이름으로한부모가족증명서" in packed(detail):
            text.append("본인 이름으로 한부모가족 증명서를 발급받을 수 있는지 확인해 주세요.")
        elif "부모와동일주민등록표" in packed(detail):
            text.append("부모의 자격으로 신청한다면 같은 주민등록표 요건과 분리 거주 예외도 확인해야 해요.")
        return answer(text,page)
    income_ranks=[r for r,s in rules["ranks"].items() if s["type"]=="income"]
    if selected in ("해당 없음","모름") and (rank is None or rank not in income_ranks):
        if selected=="모름": text.append("우선 자격에 해당하는지는 증명서를 확인해야 해요.")
        text.append(rank_overview(rules,income_ranks))
        return answer(text,page,"rank","소득·자산을 어느 순위 기준으로 먼저 확인할까요?",tuple(f"{r}순위" for r in income_ranks))
    if (rank in rules["ranks"] and rules["ranks"][rank]["type"]=="status") or (profile.get("rankUnknown") is True and groups):
        text.append(rank_overview(rules) if rank is None else f"{rank}순위는 해당 가구의 자격을 먼저 확인해요.")
        return answer(text,page,"priorityGroup","해당하는 자격 유형이 있으신가요?",tuple(groups)+("해당 없음","모름"))
    text.append(rank_overview(rules))
    return answer(text,page,"rank","어느 순위의 자격을 먼저 확인해 볼까요?",tuple(f"{r}순위" for r in sorted(rules["ranks"]))+("순위를 잘 모르겠어요",))


def brief(c,nid,profile,candidates):
    """Read only candidate pages whose originals and text have been verified."""
    from decision import APPLICANT, RESIDENCY, assess, route_section
    group_page=heading_page=single_page=None
    group_text=""
    for page in candidates:
        if rules:=youth_rules(page):
            return youth_brief(page,rules,profile)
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
        if not profile.get("home"):
            return answer(text,single_page,"home","본인 명의로 소유한 주택이 있으신가요?",("무주택이에요","본인 명의 주택이 있어요"))
        text.append("본인은 "+str(profile["home"])+"이라고 알려주셨어요. 해당 유형의 자격표도 확인해 주세요.")
        return answer(text,single_page)
    if group_page:
        text=["공고의 무주택세대구성원 요건은 공고일 기준으로 신청자와 심사 대상 세대원이 소유한 주택을 함께 확인해요."]
        if "소득" in group_text and "자산" in group_text:
            text.append("소득과 자산도 심사 대상이에요.")
        if not profile.get("home"):
            return answer(text,group_page,"home","본인 명의로 소유한 주택이 있으신가요?",("무주택이에요","본인 명의 주택이 있어요"))
        text.append(f"본인은 {profile['home']}이라고 알려주셨어요. 다른 심사 대상 세대원의 주택 보유 여부도 확인해 주세요.")
        return answer(text,group_page)
    result=answer(["현재 확인한 조건만으로는 신청 자격을 판단하기 어려워요. "
                   "공고문의 신청 자격에서 원하는 공급 유형에 해당하는 요건을 확인해 주세요."],heading_page)
    if not heading_page and candidates:
        original=candidates[0]
        result["sources"]=[dict(label=c.notices[nid]["title"]+" 원문",url=original.url.split("#")[0],
                                page=None,attachment=original.attachment)]
    return result
