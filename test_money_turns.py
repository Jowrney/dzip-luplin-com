"""Kakao money-unit choices and corrections on the Seoul second-priority application."""
from acceptance import buttons, msg
from test_dialogue import BOT, USER, DialogueFixture


class MoneyTurnTests(DialogueFixture):
    def income_question(self, user=USER):
        selected = self.open_seoul(user)
        self.click(self.choice(selected, r"^무주택이에요$"), user)
        count = self.chat("2순위", user)
        self.assertRegex(msg(count), r"몇\s*명|인원")
        prompt = self.chat("2", user)
        self.assertRegex(msg(prompt), r"본인.*부모.*(?:월평균소득|월소득)")
        self.assertEqual(self.state(user)["assessment"]["combinedCount"], 2)
        return prompt

    def ask_unit(self, user=USER):
        before = self.state(user)
        reply = self.chat("200", user)
        self.assertEqual(self.state(user)["assessment"], before["assessment"])
        self.assertEqual(self.state(user)["profile"], before["profile"])
        self.assertNotRegex(msg(reply), r"반영했|반영한 조건|총자산.{0,15}알려")
        self.assertRegex(msg(reply), r"단위|만\s*원")
        choices = (self.choice(reply, r"(?<!\d)200\s*만\s*원"), self.choice(reply, r"(?<!\d)200\s*원"))
        for button in choices:
            self.assertEqual(button["action"], "message")
            self.assertTrue(button["extra"])
        return choices

    def assert_income_confirmed(self, response, value, user=USER):
        state = self.state(user)
        a = state["assessment"]
        self.assertEqual((a["combinedIncome"], a["assessmentMonthlyIncome"]), (value, value))
        self.assertEqual((a["rank"], a["combinedCount"], a["assessmentFamilySize"]), (2, 2, 2))
        self.assertNotIn("ownIncome", a)
        self.assertNotIn("combinedAssets", a)
        self.assertEqual(state["profile"]["income"], 4320)
        amount = r"(?<![\d,])200\s*원" if value == 200 else r"(?<![\d,])(?:2,?000,?000\s*원|200\s*만\s*원)"
        self.assertRegex(msg(response), amount)
        questions = [line for line in msg(response).splitlines() if "?" in line]
        self.assertEqual(len(questions), 1, msg(response))
        self.assertIn("총자산", questions[0])
        self.assertIn("쪽", msg(response))

    def test_confirm_unit_by_button_or_text_and_never_apply_a_replayed_amount_to_assets(self):
        for i, (value, direct) in enumerate(((2_000_000, False), (200, False), (2_000_000, True), (200, True))):
            with self.subTest(value=value, direct=direct):
                user = f"synthetic-unit-{i}"
                self.income_question(user)
                options = self.ask_unit(user)
                self.restart()
                if direct:
                    response = self.chat("200만 원" if value == 2_000_000 else "200원", user)
                else:
                    response = self.click(options[0 if value == 2_000_000 else 1], user)
                self.assert_income_confirmed(response, value, user)
                expected = self.state(user)["assessment"]
                for old in options:
                    self.click(old, user)
                    self.assertEqual(self.state(user)["assessment"], expected)

    def test_foreign_expired_and_pre_introduction_unit_buttons_do_not_set_any_amount(self):
        self.income_question()
        old = self.ask_unit()[0]
        self.income_question("other")
        self.ask_unit("other")
        other = self.state("other")
        self.click(old, "other")
        self.assertEqual(self.state("other"), other)
        menu = self.chat("37세 서울")
        self.assertTrue(any("공고" in button["label"] for button in buttons(menu)))
        restarted = self.state()
        self.assertEqual(restarted["profile"]["age"], 37)
        self.assertFalse(restarted.get("id"))
        self.click(old)
        self.assertEqual(self.state(), restarted)
        self.income_question("expired")
        expired = self.ask_unit("expired")[1]
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET expires=0 WHERE id=?", (self.store.uid(BOT, "expired"),))
        self.click(expired, "expired")
        self.assertFalse(self.state("expired").get("id"))
        self.assertFalse(self.state("expired").get("assessment"))

    def test_bare_number_at_money_prompt_is_not_a_rank_or_household_count(self):
        self.income_question()
        before = self.state()["assessment"]
        reply = self.chat("3")
        self.assertEqual(self.state()["assessment"], before)
        self.assertEqual((before["rank"], before["combinedCount"]), (2, 2))
        old = self.choice(reply, r"(?<!\d)3\s*만\s*원")
        menu = self.chat("다른 공고 찾기")
        self.click(self.choice(menu, r"^2번 공고$"))
        other = self.state()
        self.click(old)
        self.assertEqual(self.state(), other)

    def test_parent_only_income_is_not_the_combined_monthly_income(self):
        self.income_question()
        before = self.state()
        response = self.chat("부모님만 월소득 200만원이에요")
        self.assertEqual(self.state()["assessment"], before["assessment"])
        self.assertEqual(self.state()["profile"], before["profile"])
        self.assertRegex(msg(response), r"본인|합산")
        self.assert_income_confirmed(self.chat("본인과 부모 합산 월소득은 200만원이에요"), 2_000_000)

    def test_explicit_monthly_income_correction_repairs_saved_amount_while_assets_are_pending(self):
        self.income_question()
        self.chat("200원")
        # Before unit clarification, an unqualified 200 left exactly this persisted assessment.
        before = self.state()["assessment"]
        self.assertEqual((before["combinedIncome"], before["assessmentMonthlyIncome"]), (200, 200))
        self.restart()
        fixed = self.chat("월소득 200만원으로 정정")
        self.assert_income_confirmed(fixed, 2_000_000)
