import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from corpus import Page, active, lines
from decision import RESIDENCY, assess, route_section


class SaleDecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus=active()
        cls.target=next(n["id"] for n in cls.corpus.notices.values() if "잔여세대 선착순 일반매각" in n["title"])
        for file in cls.corpus.bundle(cls.target)[0]:
            page=cls.corpus.page(cls.target,file)
            parsed=route_section(page)
            if parsed:
                cls.page=page
                cls.age,cls.clauses=parsed
                cls.read={line.key:(line.text,page) for line in cls.clauses}
                break
        cls.profile={"applicantKind":"개인","registryAgeAtNotice":cls.age,"registryResidencePeriod":RESIDENCY[0]}

    def evaluate(self,profile=None,entries=None,question="개인 신청 자격은 가능한가요?"):
        return assess(self.corpus,self.target,self.read if entries is None else entries,
                      self.profile if profile is None else profile,question)

    def test_verified_complete_personal_route(self):
        answer=self.evaluate()
        self.assertEqual(answer["decision"],"가능")
        self.assertEqual(set(answer["refs"]),set(self.read))
        self.assertIn("개인",answer["scope"])

    def test_ordinary_profile_and_unsupported_applicant_are_inconclusive(self):
        for profile in ({"age":45,"residence":"서울"}, {**self.profile,"applicantKind":"기관·법인"},
                        {**self.profile,"registryResidencePeriod":"국내 거주 예정"},
                        {**self.profile,"registryAgeAtNotice":True}):
            with self.subTest(profile=profile):
                self.assertEqual(self.evaluate(profile=profile)["decision"],"확인필요")

    def test_closed_route_with_independent_exclusions(self):
        self.assertEqual(self.evaluate(profile={"applicantKind":"개인","registryAgeAtContract":self.age-1})["decision"],"불가")
        self.assertEqual(self.evaluate(profile={"applicantKind":"개인","registryResidencePeriod":RESIDENCY[1]})["decision"],"불가")
        self.assertEqual(self.evaluate(profile={**self.profile,"registryAgeAtContract":self.age-1})["decision"],"확인필요")

    def test_no_citations_missing_clause_and_foreign_page(self):
        for omitted in self.read:
            subset={key:value for key,value in self.read.items() if key!=omitted}
            self.assertEqual(self.evaluate(entries=subset)["decision"],"확인필요")
        self.assertEqual(self.evaluate(entries={})["decision"],"확인필요")
        wrong=dict(self.read)
        key=next(iter(wrong))
        wrong[key]=(wrong[key][0],replace(self.page,target="another"))
        self.assertEqual(self.evaluate(entries=wrong)["decision"],"확인필요")

    def test_no_extension_to_other_questions(self):
        for q in ("2순위 신청 자격을 알려주세요","당첨될 수 있나요?","우선공급 예외는요?","법인은 신청 가능한가요?"):
            with self.subTest(q=q):
                self.assertEqual(self.evaluate(question=q)["decision"],"확인필요")

    def test_text_controls_threshold_and_additional_conditions_fail_closed(self):
        group=self.clauses
        source=self.page
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"test.md"
            class Fixture:
                notices={"sample":{"title":"공개 단위 검사","files":[{}]}}
                def bundle(self,nid): return ({"test.md":{}},{})
                def page(self,nid,name): return self.current_page
            sample=Fixture()
            def run(age_clause,more="",other=""):
                raw="\n\n".join(("4. 신청 자격",age_clause,group[1].text,group[2].text,more,
                                  "5. 계약 일정",other))
                path.write_text(raw,encoding="utf8")
                page=Page("sample","test.md",source.page,1,"검사","/test",lines(raw,"sample.test"),str(path))
                sample.current_page=page
                return assess(sample,"sample",{r.key:(r.text,page) for r in page.records},
                              self.profile,"개인 신청 자격")["decision"]
            age_clause=group[0].text
            self.assertEqual(run(age_clause),"가능")
            self.assertEqual(run(age_clause.replace(str(self.age)+"세",str(self.age+4)+"세")),"확인필요")
            self.assertEqual(run(age_clause,"• 보유 자산 추가 확인이 필요합니다."),"확인필요")
            self.assertEqual(run(age_clause,other="단, 거주자만 신청할 수 있습니다."),"확인필요")


if __name__=="__main__":
    unittest.main()
