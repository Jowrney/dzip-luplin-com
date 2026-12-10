"""Kakao turns and saved sessions, using the bundled notices and local model doubles."""
import gc
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import dialogue
import models
from acceptance import AT, SEOUL, buttons, msg
from corpus import active
from engine import intent


CLOCK = datetime.fromisoformat(AT)
BOT = "fixture-bot"
USER = "fixture-user"
FAMILY_PROMPT = "심사 대상 가구는 본인을 포함해 몇 명인가요?"
HOME_PROMPT = "본인 명의로 소유한 주택이 있으신가요?"
STUDENT_PROMPT = "현재 대학교에 재학 중이거나 입학·복학 예정이신가요?"
LEGACY_CHOICES = {HOME_PROMPT: ["무주택이에요", "본인 명의 주택이 있어요"],
                  STUDENT_PROMPT: ["재학 중이에요", "학생이 아니에요"]}
PROFILE = {"age": 34, "marriage": "미혼", "income": 4320, "home": "무주택"}


class DialogueTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="dzip-dialogue-")))
        # sqlite3 releases statement-cache cycles on collection, before Windows unlinks the DB.
        self.addCleanup(gc.collect)
        self.restart()
        self.enterContext(patch.object(models, "available", return_value=None))
        outcome = {"text": "가상 모델의 테스트 응답입니다.", "sources": [], "decision": "확인필요"}
        self.model = self.enterContext(patch.object(models, "analyze", return_value=[{"models": [outcome]}]))
        self.sol = self.enterContext(patch.object(models, "Sol", side_effect=AssertionError("external Sol call")))
        self.qwen = self.enterContext(patch.object(models, "Qwen", side_effect=AssertionError("external Qwen call")))
        self.expected_model_calls = 0
        self.addCleanup(self.check_model_calls)

    def check_model_calls(self):
        self.assertEqual(self.model.call_count, self.expected_model_calls)
        self.sol.assert_not_called()
        self.qwen.assert_not_called()

    def restart(self):
        if hasattr(self, "store"):
            self.store.pool.shutdown(wait=True)
        self.store = dialogue.Sessions(self.root)
        self.addCleanup(self.store.pool.shutdown)

    def chat(self, text, user=USER, extra=None):
        body = {"userRequest": {"user": {"id": user}, "utterance": text},
                "action": {"clientExtra": extra or {}}}
        return dialogue.skill(self.store, BOT, body, CLOCK)

    def click(self, button, user=USER):
        return self.chat(button["messageText"], user, button["extra"])

    def choice(self, response, label_pattern):
        choices = [b for b in buttons(response) if re.search(label_pattern, b["label"])]
        self.assertEqual(len(choices), 1, [b["label"] for b in buttons(response)])
        return choices[0]

    def assert_youth_question(self, response, question_pattern):
        text = msg(response)
        self.assertEqual(text.count("?"), 1, text)
        question = next(line for line in text.splitlines() if "?" in line)
        self.assertRegex(question, question_pattern)
        self.assertRegex(text, r"출처[^\n]*공고문 3쪽")

    def state(self, user=USER):
        return self.store.get(self.store.uid(BOT, user))

    def open_seoul(self, user=USER, marriage="미혼"):
        menu = self.chat(f"34세 {marriage}, 서울에 살고 연봉 4320만 원이에요. 서울 공고 추천", user)
        selected = self.click(self.choice(menu, r"^1번 공고$"), user)
        self.assertEqual(self.state(user)["id"], SEOUL)
        return selected

    def legacy(self, prompt, profile, user=USER):
        # Shape issued by the prior service. There was no structured pending-field descriptor.
        saved = {"gen": active().gen.name, "id": SEOUL, "ids": [SEOUL], "profile": dict(profile),
                 "menu": None, "job": None, "offer": None, "pending": None, "last": "prior-ticket",
                 "ticket": "pending-ticket-" + user, "follow": prompt,
                 "choices": LEGACY_CHOICES.get(prompt, [])}
        self.store.save(self.store.uid(BOT, user), saved)

    def short_confirmation(self, response, acknowledgement):
        text = msg(response)
        self.assertRegex(text, acknowledgement)
        self.assertLess(len(text), 500, text)
        self.assertLessEqual(text.count("?"), 1, text)
        self.assertNotRegex(text, r"재계약자격|병역의무|예비입주자로 선정된 자가 계약순번")

    def test_youth_home_button_advances_to_relevant_condition(self):
        selected = self.open_seoul()
        home = self.choice(selected, r"^무주택이에요$")
        self.assertTrue(home["extra"]["ticket"])
        self.restart()
        response = self.click(home)
        self.assertEqual(self.state()["profile"]["home"], "무주택")
        self.short_confirmation(response, "무주택")
        self.assertNotRegex(msg(response), r"(가구|세대|본인을 포함).{0,25}(몇\s*명|인원.{0,3}수)")
        self.assert_youth_question(response, r"순위|급여|소득|자산")
        self.choice(response, r"자세히|심층")

    def test_second_priority_counts_only_members_assessed_with_the_applicant(self):
        selected = self.open_seoul()
        rank_prompt = self.click(self.choice(selected, r"^무주택이에요$"))
        count_prompt = self.click(self.choice(rank_prompt, r"^2순위$"))
        self.assert_youth_question(count_prompt, r"(본인|부모).*(몇\s*명|인원)")
        self.restart()
        self.chat("0명")
        self.assertNotIn("assessmentFamilySize", self.state().get("assessment", {}))
        self.restart()
        income_prompt = self.chat("두 명")
        self.restart()
        saved = self.state()
        self.assertEqual(saved.get("assessment", {}).get("assessmentFamilySize"), 2)
        profile = saved["profile"]
        self.assertNotIn("family", profile)
        self.assertEqual(profile.get("income"), 4320)
        self.assertIn("6,452,897원", msg(income_prompt))
        self.assert_youth_question(income_prompt, r"(소득|월평균)")
        self.choice(income_prompt, r"자세히|심층")
        menu = self.chat("다른 공고 찾기")
        self.click(self.choice(menu, r"^2번 공고$"))
        switched = self.state()
        self.assertNotEqual(switched["id"], SEOUL)
        self.assertEqual(switched["profile"], profile)
        self.assertNotIn("assessmentFamilySize", switched.get("assessment", {}))
        self.assertNotIn("rank", switched.get("assessment", {}))

    def test_legacy_family_counts_survive_restart(self):
        for text, count in (("2명", 2), ("두 명", 2), ("2", 2), ("네 명", 4)):
            with self.subTest(reply=text):
                self.legacy(FAMILY_PROMPT, PROFILE)
                self.restart()
                response = self.chat(text)
                self.restart()
                self.assertEqual(self.state()["profile"], {**PROFILE, "family": count})
                people = "두" if count == 2 else "네"
                self.short_confirmation(response, rf"{count}\s*(인|명)|{people}\s*명")
                self.assert_youth_question(response, r"순위|급여|소득|자산")
                self.choice(response, r"자세히|심층")

    def test_invalid_household_count_keeps_valid_followup_available(self):
        for invalid in ("0명", "-1명", "99999명", "네"):
            with self.subTest(invalid=invalid):
                self.legacy(FAMILY_PROMPT, PROFILE)
                retry = self.chat(invalid)
                self.assertEqual(self.state()["profile"], PROFILE)
                self.short_confirmation(retry, r"몇\s*명|가구원|인원|숫자|명수")
                self.chat("두 명")
                self.assertEqual(self.state()["profile"].get("family"), 2)

    def test_yes_and_no_follow_meaning_of_previous_housing_question(self):
        before = {"age": 34, "marriage": "미혼"}
        for raw, expected in (("예", "주택 보유"), ("아니요", "무주택"),
                              ("있어요", "주택 보유"), ("없어요", "무주택")):
            with self.subTest(reply=raw):
                self.legacy(HOME_PROMPT, before)
                response = self.chat(raw)
                self.assertEqual(self.state()["profile"], {**before, "home": expected})
                self.short_confirmation(response, r"무주택|주택|집")

    def test_same_short_replies_apply_to_enrollment_after_an_enrollment_question(self):
        before = {"age": 47, "marriage": "미혼", "home": "무주택"}
        for answer, expected in (("예", "재학"), ("아니요", "해당 없음")):
            with self.subTest(reply=answer):
                self.legacy(STUDENT_PROMPT, before)
                self.chat(answer)
                self.assertEqual(self.state()["profile"], {**before, "student": expected})

    def test_marriage_reply_under_real_notice_prompt(self):
        for user, raw, expected in (("single", "미혼이에요", "미혼"), ("married", "기혼입니다", "기혼")):
            with self.subTest(reply=raw):
                selected = self.open_seoul(user, marriage="")
                response = self.click(self.choice(selected, r"^무주택이에요$"), user)
                self.assertRegex(msg(response), "혼인|결혼|미혼")
                self.assertNotIn("marriage", self.state(user)["profile"])
                answered = self.chat(raw, user)
                self.assertEqual(self.state(user)["profile"]["marriage"], expected)
                self.assertEqual(self.state(user)["profile"]["home"], "무주택")
                self.short_confirmation(answered, r"혼인|기혼|미혼|결혼")

    def test_new_schedule_question_is_not_the_answer_to_a_pending_count(self):
        self.legacy(FAMILY_PROMPT, PROFILE)
        answer = self.chat("청약 접수 시간과 신청 방법은?")
        self.assertRegex(msg(answer), r"12월\s*14일.*10시")
        self.assertRegex(msg(answer), r"5쪽")
        self.assertEqual(self.state()["profile"], PROFILE)
        self.chat("3명")
        self.assertEqual(self.state()["profile"], PROFILE)

    def test_completed_and_unasked_fields_are_not_reassigned_by_short_replies(self):
        known = {**PROFILE, "family": 2}
        self.legacy(FAMILY_PROMPT, known)
        self.chat("3명")
        self.assertEqual(self.state()["profile"], known)
        self.legacy(HOME_PROMPT, known)
        self.chat("네")
        self.assertEqual(self.state()["profile"], known)
        self.chat("아니요", user="another-user")
        self.assertEqual(self.state("another-user")["profile"], {})

    def test_replayed_and_foreign_quick_replies_cannot_change_profiles(self):
        alice = self.choice(self.open_seoul("alice"), r"^무주택이에요$")
        self.open_seoul("bob")
        bob = self.state("bob")
        self.click(alice, "bob")
        self.assertEqual(self.state("bob")["profile"], bob["profile"])
        self.assertEqual(self.state("bob")["id"], bob["id"])
        self.click(alice, "alice")
        recorded = self.state("alice")["profile"]
        self.click(alice, "alice")
        self.assertEqual(self.state("alice")["profile"], recorded)
        menu = self.chat("다른 공고 찾기", "alice")
        self.click(self.choice(menu, r"^2번 공고$"), "alice")
        new_notice = self.state("alice")["id"]
        self.assertNotEqual(new_notice, SEOUL)
        self.click(alice, "alice")
        self.assertEqual(self.state("alice")["id"], new_notice)
        self.assertEqual(self.state("alice")["profile"], recorded)

    def test_reset_discards_selection_pending_question_and_deep_consent(self):
        home = self.choice(self.open_seoul(), r"^무주택이에요$")
        self.chat("처음부터")
        self.chat("2명")
        self.click(home)
        self.assertFalse(self.state().get("id"))
        self.assertEqual(self.state()["profile"], {})
        chosen = self.open_seoul()
        confirmation = self.click(self.choice(chosen, r"^무주택이에요$"))
        offer = self.click(self.choice(confirmation, r"자세히|심층"))
        consent = self.choice(offer, r"AI 답변")
        self.chat("처음부터")
        self.click(consent)
        self.assertFalse(self.state().get("job"))
        self.assertEqual(self.state()["profile"], {})

    def test_local_reply_and_deep_offer_require_separate_model_consent(self):
        selected = self.open_seoul()
        confirmed = self.click(self.choice(selected, r"^무주택이에요$"))
        detail = self.choice(confirmed, r"자세히|심층")
        offer = self.click(detail)
        self.assertRegex(msg(offer), r"전송|보내|보냅")
        self.assertIn("Sol", msg(offer))
        self.assertRegex(msg(offer), r"조건|소득|프로필")
        evidence = self.choice(offer, r"원문 근거")
        local = self.click(evidence)
        self.assertIn("출처", msg(local))
        consent = self.choice(self.chat("자세히"), r"AI 답변")
        self.assertEqual(consent["action"], "message")
        self.assertEqual(consent["messageText"], consent["label"])
        self.assertTrue(consent["extra"]["deep"])
        self.click(consent, "another-user")
        self.chat(consent["messageText"])
        self.chat("분석 상태 확인", extra=consent["extra"])
        self.model.assert_not_called()
        fresh_consent = self.choice(self.chat("자세히"), r"AI 답변")
        self.assertNotEqual(fresh_consent["extra"], consent["extra"])
        self.click(consent)
        self.model.assert_not_called()
        self.expected_model_calls = 1
        self.click(fresh_consent)
        # Wait for the real session job, which runs only the local analysis double.
        for future, _ in self.store.jobs.values():
            future.result(timeout=3)
        self.click(fresh_consent)
        self.model.assert_called_once()
        self.assertEqual(self.model.call_args.args[0], SEOUL)

    def test_original_evidence_repeats_the_verified_answer_for_each_question(self):
        self.open_seoul()
        cases = (("임대료와 보증금은?", "2쪽", ("40%", "50%")),
                 ("온라인 서류제출은 언제예요?", "5쪽", ("12월 21일", "12월 23일")))
        for question, page, facts in cases:
            with self.subTest(question=question):
                initial = self.chat(question)
                verified = msg(initial)
                for fact in facts:
                    self.assertIn(fact, verified)
                self.assertRegex(verified, rf"출처[^\n]*공고문 {page}")
                offer = self.click(self.choice(initial, r"자세히|심층"))
                evidence_button = self.choice(offer, r"원문 근거")
                self.restart()
                self.assertEqual(msg(self.click(evidence_button)), verified)

    def test_rent_amount_uses_the_ranked_terms_and_explains_the_missing_monthly_price(self):
        self.open_seoul()
        response = msg(self.chat("임대료는 얼마인가요?"))
        self.assertRegex(response, r"1순위[^\n]*40%[^\n]*100\s*만\s*원")
        self.assertRegex(response, r"2\s*[·ㆍ,]\s*3순위[^\n]*50%[^\n]*200\s*만\s*원")
        self.assertIn("원 단위로 나와 있지", response)
        self.assertIn("주택내역", response)
        self.assertRegex(response, r"출처[^\n]*공고문 2쪽")
        self.assertNotRegex(response, r"계좌번호|카드결제|21쪽")
        for other in ("임대료 납부는 어디서?", "보증금 전환 금액은 얼마예요?"):
            with self.subTest(question=other):
                self.assertNotEqual(intent(other), intent("임대료는 얼마인가요?"))

    def test_deposit_conversion_rate_is_only_applied_in_its_documented_direction(self):
        self.open_seoul()
        answer = msg(self.chat("보증금 전환이율은?"))
        for fact in ("보증금", "월 임대료를 낮출 때", "연 6%", "기본 월 임대료의 최대 60%",
                     "하한기준액", "실제 적용 시점", "공고문 2쪽"):
            self.assertIn(fact, answer)
        self.assertNotRegex(answer, r"시세|40%|50%")
        for query in ("보증금을 월세로 전환할 때 이율은?", "보증금 대출 전환이율은?"):
            with self.subTest(question=query):
                missing = msg(self.chat(query))
                self.assertIn("확인할 수 없", missing)
                self.assertNotIn("%", missing)


if __name__ == "__main__":
    unittest.main()
