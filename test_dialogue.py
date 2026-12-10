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


class DialogueFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="dzip-dialogue-")))
        # sqlite3 releases statement-cache cycles on collection, before Windows unlinks the DB.
        self.addCleanup(gc.collect)
        self.restart()
        self.enterContext(patch.object(models, "available", return_value=None))
        outcome = {"text": "가상 모델의 테스트 응답입니다.", "sources": [], "decision": "확인필요",
                   "status": "검증 완료", "provider": "qwen", "model": "fixture-model"}
        self.model = self.enterContext(patch.object(models, "analyze", return_value=[{"event": "result", "models": [outcome]}]))
        self.sol = self.enterContext(patch.object(models, "Sol", side_effect=AssertionError("external Sol call")))
        self.openai = self.enterContext(patch.object(models, "OpenAIResponses", side_effect=AssertionError("unexpected OpenAI call")))
        self.qwen = self.enterContext(patch.object(models, "Qwen", side_effect=AssertionError("external Qwen call")))
        self.expected_model_calls = 0
        self.addCleanup(self.check_model_calls)

    def check_model_calls(self):
        self.assertEqual(self.model.call_count, self.expected_model_calls)
        self.sol.assert_not_called()
        self.openai.assert_not_called()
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
        self.assertRegex(text, r"출처[^\n]*공고문 (?:\d+·)*3(?:·\d+)*쪽")

    def state(self, user=USER):
        return self.store.get(self.store.uid(BOT, user))

    def open_seoul(self, user=USER, marriage="미혼"):
        menu = self.chat(f"34세 {marriage}, 서울에 살고 연봉 4320만 원이에요. 서울 공고 추천", user)
        selected = self.click(self.choice(menu, r"^1번 공고$"), user)
        self.assertEqual(self.state(user)["id"], SEOUL)
        return selected

    def assert_no_ai_offer(self, response):
        self.assertNotRegex(" ".join(b["label"] for b in buttons(response)), r"AI 답변|공고 분석|Qwen")
        self.assertNotIn("Qwen", self.visible_text(response))

    @staticmethod
    def visible_text(response):
        return "\n".join(b["simpleText"]["text"] for b in response["template"]["outputs"])

    def completed_seoul(self, user=USER):
        before = self.model.call_count
        menu = self.chat("34세 미혼, 서울에 살고 연봉 4320만 원이에요. "
                         "연락 메모 qa-person@example.invalid. 서울 공고 추천", user)
        self.assert_no_ai_offer(menu)
        response = self.click(self.choice(menu, r"^1번 공고$"), user)
        for text, is_button in (("무주택이에요", True), ("3순위", False), ("200", False), ("200만 원", True),
                                ("1억 원", False), ("차량 없음", True), ("일반 내국인", True)):
            self.assert_no_ai_offer(response)
            if is_button:
                response = self.click(self.choice(response, "^" + re.escape(text) + "$"), user)
            else:
                response = self.chat(text, user)
        self.assertEqual(self.state(user)["id"], SEOUL)
        self.assertFalse(self.state(user).get("pendingField"))
        self.assertIn("3순위", self.visible_text(response))
        self.assertEqual(self.model.call_count, before)
        consent = self.choice(response, r"^AI 답변 받기$")
        self.assertEqual(consent["extra"]["provider"], "qwen")
        self.assertIn("Qwen", self.visible_text(response))
        self.assertRegex(self.visible_text(response), r"보내|보냅|전송")
        return response

    def original_from(self, response, user=USER):
        if not any("원문 근거" in b["label"] for b in buttons(response)):
            response = self.click(self.choice(response, r"자세히|심층"), user)
        if any("원문 근거" in b["label"] for b in buttons(response)):
            response = self.click(self.choice(response, r"원문 근거"), user)
        return response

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

class DialogueTests(DialogueFixture):
    def test_youth_home_button_advances_to_relevant_condition(self):
        selected = self.open_seoul()
        home = self.choice(selected, r"^무주택이에요$")
        self.assertTrue(home["extra"]["ticket"])
        self.restart()
        response = self.click(home)
        self.assertEqual(self.state()["profile"]["home"], "무주택")
        self.short_confirmation(response, "무주택")
        self.assertNotRegex(msg(response), r"(가구|세대|본인을 포함).{0,25}(몇\s*명|인원.{0,3}수)")
        self.assert_youth_question(response, r"수급|한부모|차상위|급여|유형|해당")
        self.assertEqual(self.state()["pendingField"], "priorityGroup")
        for group in ("수급", "한부모", "차상위"):
            self.assertIn(group, msg(response))
        self.choice(response, r"자세히|심층")

    def open_unknown_rank(self, user=USER):
        # Copy of a button and SQLite payload actually issued by the previous release.
        # Synthetic ids and tickets are sufficient; these digest values describe the prior public text.
        label = "순위를 잘 모르겠어요"
        ticket = "synthetic-previous-rank-ticket"
        unknown = {"action": "message", "label": label, "messageText": label, "extra": {"ticket": ticket}}
        saved = {"gen": active().gen.name, "profile": {**PROFILE, "residence": "서울", "region": "서울"},
                 "assessment": {}, "menu": None, "ids": [SEOUL, "n60bd0b3df075"], "id": SEOUL, "ticket": ticket,
                 "pending": None, "job": None, "follow": "어느 순위의 자격을 먼저 확인해 볼까요?", "pendingField": "rank",
                 "shownConditions": ["8b2a3f2214c6add437ce", "99e44a58620fd0759346", "794988d0ab799d440529"],
                 "offer": None, "last": "synthetic-previous-home-ticket", "question": "신청 자격 조건을 확인해 주세요.",
                 "brief": True, "evidenceFor": SEOUL, "choices": ["1순위", "2순위", "3순위", label],
                 "evidence": "공고일 기준 34세라면 19~39세 청년 연령 요건에 해당해요.\n"
                             "미혼이고 본인은 무주택이라고 알려주셨어요.\n"
                             "1순위는 수급자 가구·지원대상 한부모가족·차상위계층 가구, "
                             "2순위는 본인과 부모의 소득·자산, 3순위는 본인의 소득·자산을 확인해요.\n\n출처 · 공고문 3쪽"}
        self.store.save(self.store.uid(BOT, user), saved)
        self.restart()
        groups = self.click(unknown, user)
        self.assertNotRegex(msg(groups), r"이미 반영|이전 상담")
        self.assert_youth_question(groups, r"해당|가구|유형|자격|급여|받|있")
        for target in ("1순위", "수급", "한부모", "차상위"):
            self.assertIn(target, msg(groups))
        return unknown, groups

    def test_unknown_rank_button_is_applied_once_and_stays_with_its_notice(self):
        unknown, groups = self.open_unknown_rank()
        before = self.state()
        self.assertNotIn("rank", before["assessment"])
        duplicate = self.click(unknown)
        self.assertRegex(msg(duplicate), r"이미 반영|이전 상담")
        self.assertEqual(self.state(), before)

        group_unknown = self.choice(groups, r"^모름$")
        self.click(group_unknown)
        self.assertEqual(self.state()["pendingField"], "combinedCount")
        remembered = self.state()["assessment"]
        schedule = self.chat("청약 접수는 언제인가요?")
        self.assertRegex(msg(schedule), r"12월\s*14일.*10시")
        self.assertIn("5쪽", msg(schedule))
        self.assertFalse(self.state().get("pendingField"))
        self.assertEqual(self.state()["assessment"], remembered)
        menu = self.chat("다른 공고 찾기")
        self.click(self.choice(menu, r"^2번 공고$"))
        self.restart()
        changed = self.state()
        self.assertNotEqual(changed["id"], SEOUL)
        for stale in (unknown, group_unknown):
            self.assertIn("이전", msg(self.click(stale)))
            self.assertEqual(self.state(), changed)

    def test_known_first_priority_type_is_not_treated_as_a_numeric_rank(self):
        _, groups = self.open_unknown_rank()
        single_parent = self.choice(groups, r"한부모")
        self.restart()
        response = self.click(single_parent)
        self.assertEqual(self.state()["assessment"].get("priorityGroup"), single_parent["label"])
        self.assertNotIn(self.state().get("pendingField"), ("rank", "priorityGroup"))
        self.assert_youth_question(response, r"본인.*한부모가족\s*증명서")
        self.assertNotIn("이미 반영", msg(response))

    def test_first_turn_benefit_and_resident_facts_avoid_lower_rank_financial_questions(self):
        menu = self.chat("34세 미혼, 무주택이에요, 서울에서 공고 추천, 저는 일반 내국인이에요, 제가 주거급여를 받고 있어요")
        selected = self.click(self.choice(menu, r"^1번 공고$"))
        self.restart()
        state = self.state()
        self.assertEqual(state["id"], SEOUL)
        self.assertEqual(state["assessment"]["priorityGroup"], "수급자 가구")
        self.assertEqual(state["assessment"]["benefitHolder"], "본인")
        self.assertEqual(state["assessment"]["residentStatus"], "일반 내국인")
        self.assertRegex(msg(selected), r"수급자 가구[^\n]*1순위|1순위[^\n]*수급자 가구")
        self.assertIn("3쪽", msg(selected))
        self.assertNotIn("?", msg(selected))
        self.assertFalse(state.get("pendingField"))
        self.assert_no_ai_offer(selected)
        summary = self.click(self.choice(selected, r"^최종 조건 요약 보기$"))
        self.assertEqual(self.choice(summary, r"^AI 답변 받기$")["extra"]["provider"], "qwen")
        self.assertIn("Qwen", self.visible_text(summary))
        self.model.assert_not_called()

    def test_undetermined_priority_keeps_parent_and_applicant_assessments_separate(self):
        _, groups = self.open_unknown_rank()
        prompt = self.click(self.choice(groups, r"^모름$"))
        self.assert_youth_question(prompt, r"(본인|부모).*(몇\s*명|인원)")
        self.assertEqual(self.state()["pendingField"], "combinedCount")
        self.assertFalse(any(re.fullmatch(r"\d순위", b["label"]) for b in buttons(prompt)))
        values = {"combinedCount": ("두 명", 2), "combinedIncome": ("420만 원", 4_200_000),
                  "combinedAssets": ("2억 원", 200_000_000), "combinedCar": ("5000만 원", 50_000_000),
                  "ownIncome": ("310만 원", 3_100_000), "ownAssets": ("1억 원", 100_000_000),
                  "ownCar": ("800만 원", 8_000_000)}
        given = {}
        visited = set()
        while field := self.state().get("pendingField"):
            self.assertLess(len(visited), 15, msg(prompt))
            self.assertNotIn(field, visited, msg(prompt))
            visited.add(field)
            self.assertNotIn(field, ("age", "home", "marriage", "income", "rank", "priorityGroup"))
            if field in ("combinedCarOwned", "ownCarOwned"):
                self.restart()
                prompt = self.click(self.choice(prompt, r"^차량 있음$"))
                continue
            if field == "residentStatus":
                local = self.choice(prompt, r"일반\s*내국인")
                self.restart()
                prompt = self.click(local)
                status = self.state()
                self.assertEqual({**status["profile"], **status["assessment"]}.get(field), "일반 내국인")
                continue
            if field not in values:
                self.restart()
                prompt = self.chat("모름")
                continue
            self.assert_youth_question(prompt, r"본인|부모|신청자")
            self.restart()
            text, expected = values[field]
            prompt = self.chat(text)
            given[field] = expected
            assessment = self.state()["assessment"]
            self.assertEqual({k: v for k, v in assessment.items() if k in values}, given)
            self.assertEqual(assessment.get("priorityGroup"), "모름")
        self.assertEqual(set(given), set(values))
        self.assertRegex(msg(prompt), r"1순위|우선")
        self.assertIn("2순위", msg(prompt))
        self.assertIn("3순위", msg(prompt))
        self.assertNotIn("family", self.state()["profile"])
        self.assertEqual(self.state()["profile"]["income"], 4320)

    def test_repeated_unknown_answers_end_in_a_summary_and_allow_a_schedule_question(self):
        selected = self.open_seoul()
        groups = self.click(self.choice(selected, r"^무주택이에요$"))
        prompt = self.click(self.choice(groups, r"^모름$"))
        self.assertEqual(self.state()["pendingField"], "combinedCount")
        visited = set()
        while field := self.state().get("pendingField"):
            self.assertLess(len(visited), 15, msg(prompt))
            self.assertNotIn(field, visited, msg(prompt))
            self.assertNotIn(field, ("rank", "priorityGroup"))
            visited.add(field)
            self.restart()
            self.assertEqual(self.state()["pendingField"], field)
            prompt = self.chat("모름")
        self.assertTrue(visited)
        self.assertEqual(self.state()["assessment"].get("priorityGroup"), "모름")
        self.assertTrue(visited.issubset(self.state()["assessment"].get("deferredFields", [])))
        summary = msg(prompt)
        self.assertNotRegex(summary, r"이미 반영|어느 순위|어떤 순위")
        self.assertRegex(summary, r"미확인|확인.{0,6}필요|보류|확인.{0,4}남|아직 확인할 항목")
        self.assertRegex(summary, r"1순위.{0,12}(복지|우선|자격)")
        self.assertIn("3쪽", summary)
        topics = {"combinedCount": r"인원|가구원|인\s*가구", "combinedIncome": "소득", "ownIncome": "소득",
                  "combinedAssets": "자산", "ownAssets": "자산", "combinedCar": "자동차|차량",
                  "ownCar": "자동차|차량", "residentStatus": "국적|내국인|거주"}
        for field in visited & topics.keys():
            self.assertRegex(summary, topics[field], field)
        self.assertRegex(summary, "부모")
        self.assertRegex(summary, "본인")
        schedule = self.chat("청약 접수는 언제인가요?")
        self.assertRegex(msg(schedule), r"12월\s*14일.*10시")
        self.assertIn("5쪽", msg(schedule))
        self.assertFalse(self.state().get("pendingField"))

    def test_second_priority_counts_only_members_assessed_with_the_applicant(self):
        selected = self.open_seoul()
        self.click(self.choice(selected, r"^무주택이에요$"))
        count_prompt = self.chat("2순위")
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
                self.assert_youth_question(response, r"수급|한부모|차상위|급여|유형|해당")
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
        offer = self.completed_seoul()
        consent = self.choice(offer, r"^AI 답변 받기$")
        self.chat("처음부터")
        self.click(consent)
        self.assertFalse(self.state().get("job"))
        self.assertEqual(self.state()["profile"], {})

    def test_local_reply_and_deep_offer_require_separate_model_consent(self):
        confirmed = self.open_seoul()
        detail = self.click(self.choice(confirmed, r"자세히|심층"))
        self.assert_no_ai_offer(detail)
        local = self.original_from(confirmed)
        self.assertIn("출처", msg(local))
        self.chat("처음부터")
        offer = self.completed_seoul()
        consent = self.choice(offer, r"AI 답변")
        self.assertEqual(consent["action"], "message")
        self.assertEqual(consent["messageText"], consent["label"])
        self.assertTrue(consent["extra"]["deep"])
        self.click(consent, "another-user")
        self.chat(consent["messageText"])
        self.chat("분석 상태 확인", extra=consent["extra"])
        self.model.assert_not_called()
        self.chat("처음부터")
        fresh_consent = self.choice(self.completed_seoul(), r"AI 답변")
        self.assertNotEqual(fresh_consent["extra"], consent["extra"])
        self.click(consent)
        self.model.assert_not_called()
        notice = self.visible_text(offer)
        self.assertRegex(notice, r"전송|보내|보냅")
        self.assertRegex(notice, r"조건|소득|프로필")
        self.assertIn("Qwen", notice)
        self.expected_model_calls = 1
        self.click(fresh_consent)
        # Wait for the real session job, which runs only the local analysis double.
        for future, _ in self.store.jobs.values():
            future.result(timeout=3)
        self.click(fresh_consent)
        self.model.assert_called_once()
        self.assertEqual(self.model.call_args.args[0], SEOUL)
        self.assertEqual(self.model.call_args.kwargs["mode"], "qwen")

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
                self.restart()
                self.assertEqual(msg(self.original_from(initial)), verified)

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
