"""Model selection over real Kakao buttons, SQLite jobs and local evidence."""
import inspect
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
MODES = {"openai": r"^OpenAI(?!.*(?:비교|Qwen))", "qwen": r"^Qwen(?!.*비교)", "api_compare": r"비교"}


class KakaoModelTests(DialogueFixture):
    def setUp(self):
        super().setUp()
        # Block network I/O even if a provider double is unexpectedly bypassed.
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("external connection")))
        page = active().page(SEOUL, "N003.md")
        local = {"text": "공고문 소득 표", "sources": [page.citation()], "modelCalls": 0}
        self.enterContext(patch.object(models, "consult", return_value=(local, [page])))
        self.enterContext(patch.object(models, "law_search", return_value=({"version": None}, [], [])))
        self.model.side_effect = ANALYZE
        self.providers = {}
        for name, cls in (("openai", "OpenAIResponses"), ("qwen", "Qwen")):
            provider = MagicMock()
            provider.__enter__.return_value = provider
            provider.status = {"model": name, "answerGenerated": True}
            provider.usage = None
            provider.turn.side_effect = self.valid_answer
            self.enterContext(patch.object(models, cls, return_value=provider))
            self.providers[name] = provider

    @staticmethod
    def valid_answer(payload):
        body = json.loads(payload)
        key = next(k for k, line in body["evidence"] if "3순위" in line and "4,576,036원" in line)
        return json.dumps({"action": "answer", "decision": "확인필요", "followUp": "공고일에 무주택이었나요?",
                           "claims": [{"text": "4,576,036원", "refs": [key]}]}, ensure_ascii=False)

    def selection(self, user):
        self.open_seoul(user)
        local = self.chat("3순위 소득은 얼마예요? 연락 메모 qa-person@example.invalid", user)
        self.assertIn("4,576,036원", msg(local))
        offer = self.click(self.choice(local, r"자세히|심층"), user)
        menu = self.click(self.choice(offer, r"AI 답변"), user)
        self.assertRegex(msg(menu), r"전송|보내|보냅")
        self.assertIn("OpenAI", msg(menu))
        self.assertIn("Qwen", msg(menu))
        for pattern in MODES.values():
            button = self.choice(menu, pattern)
            self.assertEqual(button["action"], "message")
            self.assertEqual(button["messageText"], button["label"])
            self.assertTrue(button["extra"])
        return local, menu

    def finished(self, initial, user):
        for future, _ in list(self.store.jobs.values()):
            future.result(timeout=5)
        status = [b for b in buttons(initial) if "상태 확인" in b["label"]]
        return self.click(status[0], user) if status else initial

    def assert_local_income_evidence(self, response, user):
        if "3쪽" not in msg(response):
            response = self.click(self.choice(response, r"원문 근거"), user)
        self.assertIn("4,576,036원", msg(response))
        self.assertRegex(msg(response), r"출처[^\n]*공고문 3쪽")

    def test_each_model_choice_dispatches_once_and_only_shares_public_context(self):
        for mode, expected in (("openai", {"openai"}), ("qwen", {"qwen"}), ("api_compare", {"openai", "qwen"})):
            with self.subTest(mode=mode):
                user = "synthetic-private-id-" + mode
                already = self.model.call_count
                _, menu = self.selection(user)
                self.assertEqual(self.model.call_count, already)
                before = {n: p.turn.call_count for n, p in self.providers.items()}
                button = self.choice(menu, MODES[mode])
                self.chat(button["messageText"], user)
                self.chat(button["messageText"], user, {"deep": button["extra"]["deep"]})
                self.assertEqual(self.model.call_count, already)
                self.expected_model_calls += 1
                with ThreadPoolExecutor(max_workers=2) as workers:
                    requests = [workers.submit(self.click, button, user) for _ in range(2)]
                    replies = [req.result(timeout=5) for req in requests]
                result = self.finished(replies[0], user)
                self.click(button, user)
                self.assertEqual(self.model.call_count, already + 1)
                invocation = self.model.call_args
                args = inspect.signature(ANALYZE).bind(*invocation.args, **invocation.kwargs).arguments
                self.assertEqual((args["nid"], args["mode"]), (SEOUL, mode))
                self.assertIn("4,576,036원", msg(result))
                self.assertIn("3쪽", msg(result))
                for name, provider in self.providers.items():
                    self.assertEqual(provider.turn.call_count - before[name], int(name in expected))
                    if name in expected:
                        self.assertIn(name, msg(result).lower())
                        payload = provider.turn.call_args.args[0]
                        self.assertNotIn(user, payload)
                        self.assertNotIn("qa-person@example.invalid", payload)
                        self.assertNotIn(self.store.uid(BOT, user), payload)
                        self.assertNotIn("clientExtra", payload)

    def test_model_buttons_are_bound_to_user_notice_and_session_lifetime(self):
        _, menu = self.selection("original")
        old = self.choice(menu, MODES["qwen"])
        self.click(self.choice(menu, r"원문 근거"), "original")
        self.model.assert_not_called()
        self.selection("other")
        other_state = self.state("other")
        self.click(old, "other")
        self.assertEqual(self.state("other"), other_state)
        new_menu = self.chat("다른 공고 찾기", "original")
        self.click(self.choice(new_menu, r"^2번 공고$"), "original")
        replacement = self.state("original")
        self.assertNotEqual(replacement["id"], SEOUL)
        self.click(old, "original")
        self.assertEqual(self.state("original"), replacement)
        _, menu = self.selection("expired")
        expired = self.choice(menu, MODES["api_compare"])
        self.restart()
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET expires=0 WHERE id=?", (self.store.uid(BOT, "expired"),))
        self.click(expired, "expired")
        self.assertFalse(self.state("expired").get("id"))
        self.model.assert_not_called()

    def test_legacy_ai_button_needs_a_fresh_provider_decision(self):
        self.open_seoul()
        uid = self.store.uid(BOT, USER)
        state = self.store.get(uid)
        # Old releases issued the deep token without a chosen provider.
        state.update(offer="synthetic-old-offer", job=None)
        self.store.save(uid, state)
        self.restart()
        self.chat("AI 답변 받기", extra={"deep": "synthetic-old-offer"})
        self.model.assert_not_called()
        self.assertFalse(self.state().get("job"))

    def test_missing_key_and_provider_failures_keep_the_selected_notice_evidence(self):
        messages = (("키 누락", "키"), ("OpenAI API HTTP 401", "인증"), ("OpenAI API HTTP 403", "권한"),
                    ("OpenAI API HTTP 404", "모델.*찾을 수 없"), ("OpenAI API HTTP 429", "한도"))
        for reason, explanation in messages:
            with self.subTest(reason=reason):
                user = "synthetic-error-" + reason
                _, menu = self.selection(user)
                button = self.choice(menu, MODES["openai"])
                previous = self.model.call_count
                if reason == "키 누락":
                    with patch.object(models, "available", AVAILABLE), patch.object(models, "secret", return_value=None):
                        result = self.click(button, user)
                    self.assertEqual(self.model.call_count, previous)
                else:
                    self.providers["openai"].turn.side_effect = models.ModelError(reason)
                    self.expected_model_calls += 1
                    result = self.finished(self.click(button, user), user)
                self.assertRegex(msg(result), explanation)
                if reason != "키 누락":
                    self.assertIn(reason[-3:], msg(result))
                self.assert_local_income_evidence(result, user)

    def test_another_provider_selection_during_generation_keeps_the_original_job(self):
        user = "synthetic-pending-model"
        _, menu = self.selection(user)
        entered, release = Event(), Event()
        def waiting(payload):
            entered.set()
            if not release.wait(timeout=5):
                raise AssertionError("provider release timed out")
            return self.valid_answer(payload)
        self.providers["openai"].turn.side_effect = waiting
        self.expected_model_calls = 1
        try:
            started = self.click(self.choice(menu, MODES["openai"]), user)
            self.assertTrue(entered.wait(timeout=3))
            other = self.click(self.choice(menu, MODES["qwen"]), user)
            self.assertRegex(msg(other), r"이미.*OpenAI")
            self.assertEqual(self.state(user)["jobMode"], "openai")
            self.assertEqual(self.model.call_count, 1)
            self.providers["qwen"].turn.assert_not_called()
        finally:
            release.set()
        self.assertIn("4,576,036원", msg(self.finished(started, user)))

    def test_unverified_model_amount_and_reference_never_replace_local_evidence(self):
        for invalid in ("amount", "citation"):
            with self.subTest(invalid=invalid):
                user = "synthetic-invalid-" + invalid
                _, menu = self.selection(user)
                def wrong(payload):
                    answer = json.loads(self.valid_answer(payload))
                    claim = answer["claims"][0]
                    if invalid == "amount":
                        claim["text"] = "987,654,321원"
                    else:
                        claim["refs"] = ["nonexistent-evidence-line"]
                    return json.dumps(answer, ensure_ascii=False)
                provider = self.providers["qwen"]
                provider.turn.side_effect = wrong
                previous = provider.turn.call_count
                self.expected_model_calls += 1
                result = self.finished(self.click(self.choice(menu, MODES["qwen"]), user), user)
                self.assertEqual(provider.turn.call_count - previous, 2)
                self.assertNotRegex(msg(result), r"987,654,321|nonexistent-evidence-line")
                self.assert_local_income_evidence(result, user)

    def test_comparison_keeps_the_verified_answer_when_the_other_provider_is_unavailable(self):
        user = "synthetic-partial-comparison"
        _, menu = self.selection(user)
        self.providers["qwen"].turn.side_effect = models.ModelError("이용 한도 초과")
        self.expected_model_calls = 1
        result = self.finished(self.click(self.choice(menu, MODES["api_compare"]), user), user)
        self.assertIn("openai", msg(result).lower())
        self.assertIn("qwen", msg(result).lower())
        self.assertIn("한도", msg(result))
        self.assert_local_income_evidence(result, user)
        for provider in self.providers.values():
            provider.turn.assert_called_once()

    def test_provider_call_limit_rejects_invalid_values_and_caps_every_comparison_member(self):
        user = "synthetic-invalid-limit"
        _, menu = self.selection(user)
        button = self.choice(menu, MODES["api_compare"])
        for invalid in (0, 6, True, "1"):
            with self.subTest(invalid=invalid):
                try:
                    self.chat(button["messageText"], user, {**button["extra"], "maxModelCalls": invalid})
                except ValueError:
                    pass  # The HTTP handler translates input validation errors to a 400 response.
                self.assertFalse(self.state(user).get("job"))
                self.model.assert_not_called()

        # A request for more local evidence would otherwise trigger a second provider call.
        for provider in self.providers.values():
            provider.turn.side_effect = None
            provider.turn.return_value = json.dumps({"action": "lookup", "pages": [{"attachment": 1, "page": 3}]})
        for cap, expected in ((1, 1), (None, 5)):
            with self.subTest(cap=cap):
                user = f"synthetic-limit-{expected}"
                _, menu = self.selection(user)
                choice = self.choice(menu, MODES["api_compare"])
                extra = dict(choice["extra"])
                if cap is not None:
                    extra["maxModelCalls"] = cap
                before = {n: p.turn.call_count for n, p in self.providers.items()}
                self.expected_model_calls += 1
                response = self.finished(self.chat(choice["messageText"], user, extra), user)
                self.assert_local_income_evidence(response, user)
                self.assertEqual({n: p.turn.call_count - before[n] for n, p in self.providers.items()},
                                 {"openai": expected, "qwen": expected})
