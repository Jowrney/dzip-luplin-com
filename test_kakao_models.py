"""Kakao Qwen consent and local evidence over real buttons and SQLite sessions."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import MagicMock, patch

import models
from acceptance import SEOUL, buttons, msg
from corpus import active
from test_dialogue import BOT, USER, DialogueFixture


ANALYZE = models.analyze
AVAILABLE = models.available
AI_LABEL = "AI 답변 받기"
OLDER_CHOICES = {"OpenAI로 받기": "openai", "Qwen으로 받기": "qwen", "두 모델 비교": "api_compare"}


class KakaoModelTests(DialogueFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("external connection")))
        page = active().page(SEOUL, "N003.md")
        local = {"text": "공고문 소득 표", "sources": [page.citation()], "modelCalls": 0}
        self.enterContext(patch.object(models, "consult", return_value=(local, [page])))
        self.enterContext(patch.object(models, "law_search", return_value=({"version": None}, [], [])))
        self.model.side_effect = ANALYZE
        self.provider = MagicMock(status={"model": "qwen", "answerGenerated": True}, usage=None)
        self.provider.__enter__.return_value = self.provider
        self.provider.turn.side_effect = self.valid_answer
        self.enterContext(patch.object(models, "Qwen", return_value=self.provider))

    @staticmethod
    def valid_answer(payload):
        body = json.loads(payload)
        key = next(k for k, line in body["evidence"] if "3순위" in line and "4,576,036원" in line)
        return json.dumps({"action": "answer", "decision": "확인필요", "followUp": "공고일에 무주택이었나요?",
                           "claims": [{"text": "4,576,036원", "refs": [key]}]}, ensure_ascii=False)

    def assert_qwen_offer(self, offer):
        visible = self.visible_text(offer)
        self.assertRegex(visible, r"전송|보내|보냅")
        self.assertRegex(visible, r"조건|소득|프로필")
        self.assertIn("Qwen", visible)
        labels = [b["label"] for b in buttons(offer)]
        self.assertNotRegex(msg(offer) + str(labels), r"OpenAI|두 모델 비교|Qwen으로 받기")
        button = self.choice(offer, r"^AI 답변 받기$")
        self.assertEqual((button["action"], button["messageText"]), ("message", AI_LABEL))
        self.assertTrue(button["extra"]["deep"])
        self.assertEqual(button["extra"]["provider"], "qwen")
        self.assertTrue(button["extra"]["confirm"])
        return button

    def offer(self, user):
        return self.completed_seoul(user)

    def finished(self, initial, user):
        for future, _ in list(self.store.jobs.values()):
            future.result(timeout=5)
        status = [b for b in buttons(initial) if "상태 확인" in b["label"]]
        return self.click(status[0], user) if status else initial

    def assert_local_income_evidence(self, response, user):
        if "3쪽" not in self.visible_text(response):
            response = self.original_from(response, user)
        visible = self.visible_text(response)
        self.assertIn("3순위", visible)
        self.assertRegex(visible, r"월평균소득|4,576,036원")
        self.assertRegex(visible, r"공고문 3쪽")

    def test_only_fresh_consent_calls_qwen_once_and_shares_public_context(self):
        user = "synthetic-private-fixture"
        offer = self.offer(user)
        button = self.assert_qwen_offer(offer)
        self.assert_local_income_evidence(self.original_from(offer, user), user)
        self.chat(AI_LABEL, user)
        self.chat(AI_LABEL, user, {"deep": button["extra"]["deep"]})
        self.model.assert_not_called()
        self.provider.turn.assert_not_called()
        self.chat("처음부터", user)
        button = self.assert_qwen_offer(self.offer(user))
        self.expected_model_calls = 1
        with ThreadPoolExecutor(max_workers=2) as workers:
            requests = [workers.submit(self.click, button, user) for _ in range(2)]
            replies = [req.result(timeout=5) for req in requests]
        result = self.finished(replies[0], user)
        self.click(button, user)
        self.model.assert_called_once()
        self.assertEqual((self.model.call_args.args[0], self.model.call_args.kwargs["mode"]), (SEOUL, "qwen"))
        self.assertEqual(len(self.store.jobs), 1)
        self.provider.turn.assert_called_once()
        self.assertIn("qwen", msg(result).lower())
        self.assertIn("4,576,036원", self.visible_text(result))
        self.assert_local_income_evidence(result, user)
        payload = self.provider.turn.call_args.args[0]
        for private in (user, self.store.uid(BOT, user), "qa-person@example.invalid", "clientExtra"):
            self.assertNotIn(private, payload)

    def test_consent_is_bound_to_user_notice_and_session_lifetime(self):
        old = self.assert_qwen_offer(self.offer("original"))
        self.offer("other")
        other = self.state("other")
        self.click(old, "other")
        self.assertEqual(self.state("other"), other)
        menu = self.chat("다른 공고 찾기", "original")
        self.click(self.choice(menu, r"^2번 공고$"), "original")
        replacement = self.state("original")
        self.assertNotEqual(replacement["id"], SEOUL)
        self.click(old, "original")
        self.assertEqual(self.state("original"), replacement)
        expired = self.assert_qwen_offer(self.offer("expired"))
        self.restart()
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET expires=0 WHERE id=?", (self.store.uid(BOT, "expired"),))
        self.click(expired, "expired")
        self.assertFalse(self.state("expired").get("id"))
        self.model.assert_not_called()

    def test_old_intermediate_signed_consent_and_model_buttons_cannot_start_a_job(self):
        deep, confirm = "synthetic-old-offer", "synthetic-old-choice"
        old_buttons = [(AI_LABEL, {"deep": deep}),
                       (AI_LABEL, {"deep": deep, "provider": "qwen", "confirm": confirm})] + [
            (label, {"deep": deep, "provider": mode, "confirm": confirm}) for label, mode in OLDER_CHOICES.items()]
        for label, extra in old_buttons:
            with self.subTest(label=label):
                self.open_seoul()
                uid = self.store.uid(BOT, USER)
                state = self.state()
                state.pop("finalFor", None)
                state.update(offer=deep, offerProvider="qwen", providerTicket=confirm, job=None)
                self.store.save(uid, state)
                self.restart()
                result = self.chat(label, extra=extra)
                self.assertNotIn(AI_LABEL, [b["label"] for b in buttons(result)])
                self.assert_no_ai_offer(self.chat("자세히"))
                self.assertFalse(self.state().get("job"))
                self.model.assert_not_called()
                self.provider.turn.assert_not_called()
                self.chat("처음부터")

    def test_preexisting_completed_eligibility_summary_survives_process_restart(self):
        consent = self.assert_qwen_offer(self.offer(USER))
        uid = self.store.uid(BOT, USER)
        state = self.state()
        state.pop("finalFor", None)
        self.assertTrue(state["brief"])
        self.assertFalse(state.get("pendingField"))
        self.assertEqual(state["evidenceFor"], SEOUL)
        self.store.save(uid, state)
        self.restart()
        self.expected_model_calls = 1
        result = self.finished(self.click(consent), USER)
        self.assertIn("4,576,036원", self.visible_text(result))
        self.click(consent)
        self.provider.turn.assert_called_once()

    def test_missing_qwen_key_and_provider_failures_keep_local_evidence(self):
        messages = (("키 누락", "키"), ("Qwen API HTTP 401", "인증"), ("Qwen API HTTP 403", "권한"),
                    ("Qwen API HTTP 404", "모델.*찾을 수 없"), ("Qwen API HTTP 429", "한도"))
        for reason, explanation in messages:
            with self.subTest(reason=reason):
                user = "synthetic-error-" + reason
                button = self.assert_qwen_offer(self.offer(user))
                previous = self.model.call_count
                if reason == "키 누락":
                    with patch.object(models, "available", AVAILABLE), patch.object(models, "secret", return_value=None):
                        result = self.click(button, user)
                    self.assertEqual(self.model.call_count, previous)
                else:
                    self.provider.turn.side_effect = models.ModelError(reason)
                    self.expected_model_calls += 1
                    result = self.finished(self.click(button, user), user)
                    self.assertIn(reason[-3:], msg(result))
                self.assertRegex(msg(result), explanation)
                self.assert_local_income_evidence(result, user)

    def test_running_job_supports_status_source_and_repeated_consent_without_new_request(self):
        user = "synthetic-pending"
        button = self.assert_qwen_offer(self.offer(user))
        entered, release = Event(), Event()
        def waiting(payload):
            entered.set()
            if not release.wait(timeout=5):
                raise AssertionError("provider release timed out")
            return self.valid_answer(payload)
        self.provider.turn.side_effect = waiting
        self.expected_model_calls = 1
        try:
            started = self.click(button, user)
            self.assertTrue(entered.wait(timeout=3))
            self.assertEqual(self.state(user)["jobMode"], "qwen")
            for response in (started, self.click(button, user)):
                pending = self.click(self.choice(response, r"상태 확인"), user)
                self.choice(pending, r"상태 확인")
                self.assert_local_income_evidence(self.click(self.choice(pending, r"원문 근거"), user), user)
            self.model.assert_called_once()
            self.provider.turn.assert_called_once()
        finally:
            release.set()
        self.assertIn("4,576,036원", msg(self.finished(started, user)))

    def test_unverified_model_amount_and_reference_never_replace_local_evidence(self):
        for invalid in ("amount", "citation"):
            with self.subTest(invalid=invalid):
                user = "synthetic-invalid-" + invalid
                button = self.assert_qwen_offer(self.offer(user))
                def wrong(payload):
                    answer = json.loads(self.valid_answer(payload))
                    claim = answer["claims"][0]
                    if invalid == "amount":
                        claim["text"] = "987,654,321원"
                    else:
                        claim["refs"] = ["nonexistent-evidence-line"]
                    return json.dumps(answer, ensure_ascii=False)
                self.provider.turn.side_effect = wrong
                previous = self.provider.turn.call_count
                self.expected_model_calls += 1
                result = self.finished(self.click(button, user), user)
                self.assertEqual(self.provider.turn.call_count - previous, 2)
                self.assertNotRegex(self.visible_text(result), r"987,654,321|nonexistent-evidence-line")
                self.assert_local_income_evidence(result, user)

    def test_call_limit_rejects_invalid_values_and_caps_qwen_turns(self):
        user = "synthetic-invalid-limit"
        button = self.assert_qwen_offer(self.offer(user))
        for invalid in (0, 6, True, "1"):
            with self.subTest(invalid=invalid):
                self.chat(AI_LABEL, user, {**button["extra"], "maxModelCalls": invalid})
                self.assertFalse(self.state(user).get("job"))
                self.model.assert_not_called()
        self.provider.turn.side_effect = None
        self.provider.turn.return_value = json.dumps({"action": "lookup", "pages": [{"attachment": 1, "page": 3}]})
        for cap, expected in ((1, 1), (None, 5)):
            with self.subTest(cap=cap):
                user = f"synthetic-limit-{expected}"
                button = self.assert_qwen_offer(self.offer(user))
                extra = dict(button["extra"])
                if cap is not None:
                    extra["maxModelCalls"] = cap
                before = self.provider.turn.call_count
                self.expected_model_calls += 1
                response = self.finished(self.chat(AI_LABEL, user, extra), user)
                self.assert_local_income_evidence(response, user)
                self.assertEqual(self.provider.turn.call_count - before, expected)
