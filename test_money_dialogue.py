"""Kakao income entry and correction, with a temporary session and model doubles."""
import unittest

from followups import MONEY, consume, corrected_monthly_income, merge, money_clarification, money_scope_mismatch
from test_dialogue import DialogueFixture, buttons, msg


PROMPT = "공고 기준 본인과 심사 대상 부모의 월평균소득을 원 단위로 알려주시겠어요?"


class MoneyParsingTests(unittest.TestCase):
    def test_clarify_small_unitless_values_for_money_fields_only(self):
        for field in MONEY:
            for text, n in (("1", 1), ("200", 200), ("2,300", 2300), ("99,999", 99999)):
                with self.subTest(field=field, text=text):
                    self.assertEqual(money_clarification(field, text), (n, n * 10000))
                    self.assertEqual(consume(field, PROMPT, text), ({}, False))
        self.assertIsNone(money_clarification("combinedCount", "2"))
        self.assertEqual(consume("combinedCount", "", "2"), ({"combinedCount": 2}, True))

    def test_explicit_units_cutoff_and_maximum(self):
        for text, expected in (("0", 0), ("200원", 200), ("200만원", 2_000_000),
                               ("100,000", 100_000), ("2000000", 2_000_000),
                               ("100,000,000,000,000", 10**14), ("100000000000000원", 10**14)):
            with self.subTest(text=text):
                self.assertIsNone(money_clarification("combinedIncome", text))
                self.assertEqual(consume("combinedIncome", PROMPT, text), ({"combinedIncome": expected}, True))
        for invalid in ("100000000000001", "100000000000001원", "20,00", "-200"):
            self.assertIsNone(money_clarification("combinedIncome", invalid))
            self.assertEqual(consume("combinedIncome", PROMPT, invalid), ({}, False))

    def test_scope_and_corrections(self):
        for field in ("combinedIncome", "assessmentMonthlyIncome", "ownIncome"):
            self.assertTrue(money_scope_mismatch(field, "부모만 월소득 200만원", PROMPT))
            self.assertEqual(consume(field, PROMPT, "부모만 월소득 200만원"), ({}, False))
        self.assertFalse(money_scope_mismatch("combinedIncome", "부모님 월소득도 포함하나요?", PROMPT))
        self.assertFalse(money_scope_mismatch("combinedIncome", "200만원", PROMPT))
        change = "월소득 200만원으로 정정"
        for field, rank, wording, target in (
            ("combinedAssets", None, change, "combinedIncome"),
            ("ownCar", None, change, "ownIncome"),
            ("assessmentCar", 2, change, "combinedIncome"),
            ("assessmentAssets", 3, change, "ownIncome"),
            ("ownAssets", 3, "본인과 부모 합산 " + change, "combinedIncome"),
            ("combinedCar", 2, "제 " + change, "ownIncome"),
            ("ownAssets", 3, "부모만 " + change, None),
            ("combinedIncome", 2, "월소득 200으로 정정", None),
            ("combinedAssets", 2, "연봉 5000만원으로 정정", None),
            ("combinedAssets", 2, "월소득 200만원으로 정정할까요?", None),
            ("assessmentCar", None, change, None),
        ):
            with self.subTest(field=field, rank=rank, wording=wording):
                result = corrected_monthly_income(field, wording, {"rank": rank})
                self.assertEqual(result, {target: 2_000_000} if target else {})

    def test_named_combined_monthly_income_answers_automatic_and_manual_questions(self):
        for field in ("combinedIncome", "assessmentMonthlyIncome"):
            with self.subTest(field=field):
                facts, answered = consume(field, PROMPT, "본인과 부모 합산 월소득은 200만원이에요")
                self.assertTrue(answered)
                assessment = {"rank": 2}
                merge({}, assessment, facts)
                self.assertEqual(assessment["combinedIncome"], 2_000_000)
                self.assertEqual(assessment["assessmentMonthlyIncome"], 2_000_000)


class MoneyTurnTests(DialogueFixture):
    def reach_income(self):
        notice = self.open_seoul()
        welfare = self.click(self.choice(notice, "^무주택이에요$"))
        self.click(self.choice(welfare, "^해당 없음$"))
        self.chat("1명")
        self.assertEqual(self.state()["pendingField"], "combinedIncome")

    def test_ambiguous_income_waits_for_confirmation(self):
        self.reach_income()
        answer = self.chat("200")
        self.assertEqual(self.state()["pendingField"], "combinedIncome")
        self.assertNotIn("combinedIncome", self.state()["assessment"])
        self.assertIn("200", msg(answer))
        choose_manwon = next(b for b in buttons(answer) if "만원" in b["label"].replace(" ", ""))
        self.restart()
        confirmed = self.click(choose_manwon)
        self.assertEqual(self.state()["assessment"]["combinedIncome"], 2_000_000)
        self.assertEqual(self.state()["pendingField"], "combinedAssets")
        self.assertIn("총자산", msg(confirmed))
        self.click(choose_manwon)
        self.assertNotIn("combinedAssets", self.state()["assessment"])

    def test_parent_only_and_fix_after_advancing(self):
        self.reach_income()
        self.chat("부모만 월소득 200만원")
        self.assertEqual(self.state()["pendingField"], "combinedIncome")
        self.assertNotIn("combinedIncome", self.state()["assessment"])
        self.chat("200원")
        self.assertEqual(self.state()["assessment"]["combinedIncome"], 200)
        self.assertEqual(self.state()["pendingField"], "combinedAssets")
        self.chat("월소득 200만원으로 정정")
        self.assertEqual(self.state()["assessment"]["combinedIncome"], 2_000_000)
        self.assertNotIn("combinedAssets", self.state()["assessment"])
        self.assertEqual(self.state()["pendingField"], "combinedAssets")


if __name__ == "__main__":
    unittest.main()
