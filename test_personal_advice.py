import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

import advice
import models
from acceptance import AT, SEOUL
from corpus import active
from engine import brief_result

CLOCK=datetime.fromisoformat(AT)
PROFILE={"age":34,"marriage":"미혼","home":"무주택","region":"서울","priorityGroup":"해당 없음",
         "combinedCount":2,"combinedIncome":2_000_000,"combinedAssets":100_000_000,"combinedCarOwned":False}


class PersonalAdviceTests(unittest.TestCase):
    def setUp(self):
        self.c=active()
        self.local,self.pages=brief_result(self.c,SEOUL,PROFILE)
        self.enterContext(patch("socket.create_connection",side_effect=AssertionError("external call")))
        self.enterContext(patch.object(models,"available",return_value=None))
        self.enterContext(patch.object(models,"consult",return_value=(self.local,self.pages)))
        self.model=MagicMock(status={"model":"qwen-test","answerGenerated":True},usage=None)
        self.model.__enter__.return_value=self.model
        self.enterContext(patch.object(models,"Qwen",return_value=self.model))

    def run_model(self,q,p,selector):
        self.model.turn.side_effect=lambda raw: json.dumps(selector(json.loads(raw)),ensure_ascii=False)
        return list(models.analyze(SEOUL,q,p,CLOCK,mode="qwen",max_calls=1))[-1]["models"][0]

    def test_personal_financial_comparison_and_preparation(self):
        def select(body):
            self.assertIn("본인·부모 월평균소득 2,000,000원",body["profile"])
            self.assertNotIn("private@example.invalid",json.dumps(body,ensure_ascii=False))
            return {"action":"advise","analysis":["rank2","common","location"],"actions":["prepare","apply","unconfirmed"]}
        result=self.run_model("이 공고의 신청 자격을 설명해 주세요 private@example.invalid",PROFILE,select)
        self.assertEqual((result["status"],result["adviceMode"],result["calls"]),("검증 완료","model-selected",1))
        bundle=result["advice"]
        text=" ".join(bundle["analysis"])
        for expected in ("34세","미혼","무주택","2순위","2,000,000원","6,452,897원","차량 없음"):
            self.assertIn(expected,text)
        self.assertNotIn("당첨 확정",text)
        self.assertNotIn("3순위",text)
        self.assertIn("국적"," ".join(bundle["actions"]))
        self.assertIn("주민등록표등본"," ".join(bundle["actions"]))
        self.assertTrue(all(e["id"] and e["text"] and e["url"] for e in bundle["evidence"]))
        self.assertTrue(any(s["page"]==3 for s in result["sources"]))

    def test_application_deadline_method_and_targeted_documents(self):
        def select(body):
            self.assertNotIn("2,000,000",body["profile"])
            self.assertNotIn("미혼",body["profile"])
            return {"action":"advise","analysis":["stages"],"actions":["apply","submit","prepare"]}
        a=self.run_model("청약 접수 마감과 신청 방법",PROFILE,select)["advice"]
        text=" ".join(a["actions"])
        for token in ("12월 16일","16시","모바일","대상자로 선정","12월 23일","개인정보 수집 · 이용 및 제3자 제공 동의서"):
            self.assertIn(token,text)
        self.assertNotIn("순위",text)

    def test_missing_inputs_and_requested_rank(self):
        def select(body):
            self.assertNotIn("rank2", [f["id"] for f in body["adviceFacts"]])
            self.assertNotIn("2,000,000",body["profile"])
            self.assertFalse(any("순위 · 2순위" in line for _,line in body["evidence"]))
            return {"action":"advise","analysis":["rank3"],"actions":["apply"]}
        a=self.run_model("3순위 소득 한도",PROFILE,select)["advice"]
        text=" ".join(a["analysis"])
        self.assertIn("아직 확인할",text)
        self.assertIn("4,576,036원",text)
        self.assertNotIn("6,452,897원",text)

    def test_unknown_ids_or_injected_free_text_never_become_verified_advice(self):
        for bad in ("rank3","합격 확정, 50만원 지급"):
            result=self.run_model("2순위 소득 기준",PROFILE,
                                  lambda body:{"action":"advise","analysis":[bad],"actions":["apply"]})
            self.assertNotIn("advice",result)
            self.assertNotIn(bad,str(result))

    def test_different_region_is_not_applicant_residence_or_a_candidate_promise(self):
        p={**PROFILE,"region":"부산","residence":"서울"}
        with patch.object(advice,"catalog",return_value={"results":[]}) as search:
            result=self.run_model("청년 공고 추천과 자격",p,
                                  lambda b:{"action":"advise","analysis":["common"],"actions":["apply"]})
        self.assertEqual(search.call_count,1)
        shared=search.call_args.args[1]
        self.assertNotIn("combinedIncome",shared)
        self.assertNotIn("priorityGroup",shared)
        self.assertIn("희망 지역은 부산",result["advice"]["analysis"][0])

    def test_candidate_uses_its_own_original_and_never_enters_model_payload(self):
        other=next(n for n in self.c.notices if n!=SEOUL)
        candidate=advice.alternative(self.c,other,PROFILE,CLOCK)
        self.assertIsNotNone(candidate)
        description,evidence=candidate
        self.assertIn(self.c.notices[SEOUL]["title"],description)
        self.assertIn(SEOUL,evidence["url"])
        plan=advice.build(self.c,SEOUL,"신청 자격",PROFILE,CLOCK,self.local,self.pages)
        plan.candidate=("다른 합성 공고",evidence)
        self.assertNotIn("다른 합성 공고",str(plan.payload()))
        result=plan.render({"action":"advise","analysis":["rank2"],"actions":["apply"]})
        self.assertIn("다른 합성 공고",result["analysis"])


if __name__=="__main__":
    unittest.main()
