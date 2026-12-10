"""Vehicle ownership, amounts and restored Kakao sessions for each assessment group."""
from acceptance import buttons, msg
from test_dialogue import BOT, USER, DialogueFixture


class VehicleTurnTests(DialogueFixture):
    def combined_ownership(self, user=USER):
        selected = self.open_seoul(user)
        welfare = self.click(self.choice(selected, r"^무주택이에요$"), user)
        self.click(self.choice(welfare, r"^해당 없음$"), user)
        self.chat("2명", user)
        self.chat("200만원", user)
        return self.chat("1억원", user)

    def own_ownership(self, user=USER):
        self.chat("3순위", user)
        self.chat("150만 원", user)
        return self.chat("1억 원", user)

    def ownership_buttons(self, response, parents):
        question = [line for line in msg(response).splitlines() if "?" in line]
        self.assertEqual(len(question), 1, msg(response))
        self.assertIn("본인", question[0])
        self.assertRegex(question[0], r"자동차|차량")
        if parents:
            self.assertIn("부모", question[0])
        else:
            self.assertNotIn("부모", question[0])
        replies = [self.choice(response, pattern) for pattern in
                   (r"^차량\s*없음$", r"^차량\s*있음$", r"^모르겠어요$")]
        for b in replies:
            self.assertEqual(b["action"], "message")
            self.assertEqual(b["label"], b["messageText"])
            self.assertTrue(b["extra"])
        return replies

    def test_combined_no_vehicle_skips_appraisal_and_ignores_replayed_ownership_buttons(self):
        none, had_car, _ = self.ownership_buttons(self.combined_ownership(), parents=True)
        self.restart()
        reply = self.click(none)
        after_none = self.state()["assessment"]
        self.assertEqual(after_none["combinedCar"], 0)
        self.assertNotIn("ownCar", after_none)
        self.assertNotRegex(msg(reply), r"(?:자동차|차량)(?:가액|\s*금액)[^?\n]*\?")
        for old in (none, had_car):
            self.click(old)
            self.assertEqual(self.state()["assessment"], after_none)

    def test_combined_and_own_vehicle_appraisals_stay_separate_through_replays(self):
        _, had_car, _ = self.ownership_buttons(self.combined_ownership(), parents=True)
        self.click(had_car)
        self.chat("800만 원")
        self.assertEqual(self.state()["assessment"]["combinedCar"], 8_000_000)
        _, owner, _ = self.ownership_buttons(self.own_ownership(), parents=False)
        amount = self.click(owner)
        self.assertRegex(msg(amount), r"(?:자동차|차량)(?:\s*가액|\s*금액)[^?\n]*\?")
        self.assertNotIn("ownCar", self.state()["assessment"])
        unit = self.chat("200")
        self.assertNotIn("ownCar", self.state()["assessment"])
        self.assertEqual(self.state()["assessment"]["combinedCar"], 8_000_000)
        confirmed_unit = self.choice(unit, r"200\s*만\s*원")
        self.restart()
        confirmed = self.click(confirmed_unit)
        self.assertRegex(msg(confirmed), r"2,000,000\s*원|200\s*만\s*원")
        a = self.state()["assessment"]
        self.assertEqual((a["combinedCar"], a["ownCar"]), (8_000_000, 2_000_000))
        for b in (confirmed_unit, owner, had_car):
            self.click(b)
            self.assertEqual(self.state()["assessment"], a)

    def test_applicant_without_vehicle_does_not_zero_the_combined_vehicle_amount(self):
        self.combined_ownership()
        self.chat("800만 원")
        none, _, _ = self.ownership_buttons(self.own_ownership(), parents=False)
        result = self.click(none)
        a = self.state()["assessment"]
        self.assertEqual((a["combinedCar"], a["ownCar"]), (8_000_000, 0))
        self.assertNotRegex(msg(result), r"(?:자동차|차량)(?:가액|\s*금액)[^?\n]*\?")

    def test_unknown_ownership_is_never_stored_as_zero_and_foreign_button_is_ignored(self):
        none, _, unknown = self.ownership_buttons(self.combined_ownership("first"), parents=True)
        self.combined_ownership("second")
        before = self.state("second")
        self.click(none, "second")
        self.assertEqual(self.state("second"), before)
        after = self.click(unknown, "first")
        a = self.state("first")["assessment"]
        self.assertNotIn("combinedCar", a)
        self.assertNotIn("ownCar", a)
        self.assertNotIn("차량 없음", [b["label"] for b in buttons(after)])
        self.click(none, "first")
        self.assertEqual(self.state("first")["assessment"], a)

    def test_direct_vehicle_appraisal_at_ownership_prompt_and_existing_values_are_reused(self):
        self.ownership_buttons(self.combined_ownership(), parents=True)
        self.chat("800만 원")
        stored = self.state()["assessment"]
        self.assertEqual(stored["combinedCar"], 8_000_000)
        self.assertNotIn("ownCar", stored)
        self.restart()
        resumed = self.chat("자격 상담 계속")
        self.assertNotIn("차량 없음", [b["label"] for b in buttons(resumed)])
        self.assertNotRegex(msg(resumed), r"(?:자동차|차량)(?:가액|\s*금액)[^?\n]*\?")
        self.assertEqual(self.state()["assessment"]["combinedCar"], 8_000_000)

    def test_old_in_progress_manual_appraisal_accepts_an_amount_without_requiring_ownership(self):
        selected = self.open_seoul()
        self.click(self.choice(selected, r"^무주택이에요$"))
        self.chat("2순위")
        self.chat("2명")
        self.chat("200만 원")
        self.chat("1억원")
        # Old releases asked for assessmentCar directly after assets, with no ownership state.
        old = self.state()
        old.update(pendingField="assessmentCar", follow="공고 기준 본인과 심사 대상 부모의 자동차가액을 원 단위로 알려주시겠어요?",
                   ticket="old-car-question", choices=["모르겠어요"])
        self.store.save(self.store.uid(BOT, USER), old)
        self.restart()
        result = self.chat("800만원")
        a = self.state()["assessment"]
        self.assertEqual((a["combinedCar"], a["assessmentCar"]), (8_000_000, 8_000_000))
        self.assertNotIn("ownCar", a)
        self.assertNotIn("차량 없음", [b["label"] for b in buttons(result)])
