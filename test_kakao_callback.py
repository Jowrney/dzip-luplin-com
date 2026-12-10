"""Kakao OpenBuilder callback transport and consent over synthetic skill sessions."""
import json
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from threading import Event
from unittest.mock import patch

import dialogue
import kakao_callback
from acceptance import SEOUL, msg
from test_dialogue import BOT, CLOCK, USER, DialogueFixture


URL = "https://bot-api.kakao.com/v1/bots/synthetic-bot/callback/synthetic-token"
OTHER_URL = URL.replace("synthetic-token", "other-synthetic-token")
FINAL = {"version": "2.0", "template": {"outputs": [{"simpleText": {"text": "확인한 공고문 답변"}}]}}


class CallbackTransportTests(unittest.TestCase):
    def setUp(self):
        self.https = self.enterContext(patch.object(kakao_callback, "HTTPSConnection"))
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"status":"SUCCESS"}'

    def test_fixed_destination_one_post_and_only_final_template(self):
        deadline = time.monotonic() + 250  # Correctly usable even after the first minute of a five-minute token.
        self.assertEqual(kakao_callback.CALLBACK_TTL, 300)
        self.assertTrue(kakao_callback.send_callback(URL, {**FINAL, "userRequest": {"id": "private-fixture"}}, deadline))
        self.https.assert_called_once()
        self.assertEqual(self.https.call_args.args, ("bot-api.kakao.com",))
        self.assertLessEqual(self.https.call_args.kwargs["timeout"], 3)
        self.connection.request.assert_called_once()
        request = self.connection.request.call_args
        self.assertEqual(request.args[:2], ("POST", "/v1/bots/synthetic-bot/callback/synthetic-token"))
        self.assertEqual(json.loads(request.kwargs["body"]), FINAL)
        self.connection.close.assert_called_once()

    def test_unrecognized_destinations_or_expiry_skip_transmission(self):
        urls = (None, "", "https://example.invalid/callback", URL.replace("https:", "http:"),
                URL.replace("kakao.com/", "kakao.com:8443/"), URL.replace("/callback/", "/other/"))
        for url in urls:
            with self.subTest(url=url):
                self.assertFalse(kakao_callback.valid_callback_url(url))
                self.assertFalse(kakao_callback.send_callback(url, FINAL, time.monotonic() + 300))
        self.assertFalse(kakao_callback.send_callback(URL, FINAL, time.monotonic() - 1))
        self.assertFalse(kakao_callback.send_callback(URL, {"version": "2.0", "useCallback": True}, time.monotonic() + 300))
        self.https.assert_not_called()
        with patch.object(kakao_callback.time, "monotonic", side_effect=[100, 102]):
            self.assertFalse(kakao_callback.send_callback(URL, FINAL, 102))
        self.connection.request.assert_not_called()

    def test_short_callback_path_is_limited_to_the_same_kakao_host(self):
        short = "https://bot-api.kakao.com/callback/synthetic-token"
        self.assertTrue(kakao_callback.send_callback(short, FINAL, time.monotonic() + 300))
        self.assertEqual(self.connection.request.call_args.args[:2], ("POST", "/callback/synthetic-token"))
        for invalid in ("https://example.invalid/callback/synthetic-token", "https://bot-api.kakao.com/callback/"):
            self.assertFalse(kakao_callback.valid_callback_url(invalid))

    def test_only_success_receipt_is_accepted_and_nothing_is_retried(self):
        for status, body in ((307, b""), (400, b"{}"), (200, b'{"status":"FAIL"}'),
                             (200, b'{"status":"ERROR"}'), (200, b"{}"), (200, b"invalid")):
            with self.subTest(status=status, body=body):
                self.connection.reset_mock()
                self.response.status, self.response.read.return_value = status, body
                self.assertFalse(kakao_callback.send_callback(URL, FINAL, time.monotonic() + 300))
                self.connection.request.assert_called_once()
                self.connection.close.assert_called_once()
        self.connection.reset_mock()
        self.connection.getresponse.side_effect = TimeoutError("synthetic confidential callback metadata")
        output = StringIO()
        with self.assertNoLogs(), redirect_stdout(output), redirect_stderr(output):
            self.assertFalse(kakao_callback.send_callback(URL, FINAL, time.monotonic() + 300))
        self.assertEqual(output.getvalue(), "")
        self.connection.request.assert_called_once()


class NoticeShortcutTests(DialogueFixture):
    def test_welcome_asks_age_and_region_without_a_preselected_notice(self):
        welcome = self.chat("안녕하세요")
        self.assertRegex(msg(welcome), r"안녕하세요")
        self.assertIn("나이", msg(welcome))
        self.assertIn("지역", msg(welcome))
        self.assertEqual(welcome["template"]["quickReplies"], [])
        self.assertFalse(self.state().get("id"))
        self.model.assert_not_called()

    def test_previously_issued_list_and_per_notice_analysis_buttons_are_inactive(self):
        listing = self.chat("34세 미혼 서울 공고 추천")
        self.assert_no_ai_offer(listing)
        uid = self.store.uid(BOT, USER)
        state = self.state()
        menu = state["menu"]
        # Restore exactly the previous release's list menu and per-notice capabilities.
        state["listAnalysisTickets"] = ["synthetic-row-" + str(i) for i in range(len(state["ids"]))]
        self.store.save(uid, state)
        self.restart()
        for raw, extra in (("AI 답변 받기", {"aiMenu": menu}),
                           ("1번 공고 분석", {"aiMenu": menu, "deep": menu, "provider": "qwen",
                                           "confirm": state["listAnalysisTickets"][0]})):
            response = self.chat(raw, extra=extra)
            self.assertFalse(response.get("useCallback"))
            self.assertNotIn("AI 답변 받기", [b["label"] for b in response["template"]["quickReplies"]])
            self.assertFalse(self.state().get("id"))
            self.assertFalse(self.state().get("job"))
            self.model.assert_not_called()


class CallbackSkillTests(DialogueFixture):
    def setUp(self):
        super().setUp()
        self.sent = Event()
        self.entered = Event()
        self.release = Event()
        self.delivery_done = Event()
        self.gates = []
        self.accepted = True
        def generate(*args, **kwargs):
            self.entered.set()
            if not self.release.wait(timeout=4):
                raise AssertionError("test model not released")
            return [{"event": "result", "models": [{"provider": "qwen", "text": "선택한 공고의 검증 답변",
                     "sources": [{"label": "공고문 3쪽"}]}]}]
        def deliver(url, response, deadline):
            self.sent.set()
            return self.accepted
        self.model.side_effect = generate
        real_deliver = self.store.deliver
        def complete_delivery(*args):
            try:
                return real_deliver(*args)
            finally:
                self.delivery_done.set()
        self.store.deliver = complete_delivery
        self.deliver = self.enterContext(patch.object(kakao_callback, "send_callback", side_effect=deliver))
        self.enterContext(patch.object(kakao_callback, "HTTPSConnection", side_effect=AssertionError("external request")))
        self.addCleanup(self.release.set)
        self.addCleanup(self.release_gates)

    def release_gates(self):
        for gate in self.gates:
            gate.set()

    def request(self, button, *, user=USER, url=URL, gate=None):
        if gate is None:
            gate = Event()
            gate.set()
        self.gates.append(gate)
        body = {"userRequest": {"user": {"id": user}, "utterance": button["messageText"], "callbackUrl": url},
                "action": {"clientExtra": button["extra"]}}
        return dialogue.skill(self.store, BOT, body, CLOCK, callback_ready=gate)

    def offer(self, user=USER):
        return self.completed_seoul(user)

    def assert_ack(self, response):
        self.assertEqual(response.get("version"), "2.0")
        self.assertIs(response.get("useCallback"), True)
        self.assertNotIn("template", response)
        self.assertTrue(response["data"]["text"].strip())

    def finish_generation(self):
        self.release.set()
        for future, _ in list(self.store.jobs.values()):
            future.result(timeout=3)

    def test_final_answer_goes_to_the_first_consent_only_after_response_flush(self):
        consent = self.choice(self.offer(), r"^AI 답변 받기$")
        gate = Event()
        self.expected_model_calls = 1
        ack = self.request(consent, gate=gate)
        self.assert_ack(ack)
        self.assertTrue(self.entered.wait(timeout=2))
        self.request(consent, url=OTHER_URL)
        self.finish_generation()
        self.assertFalse(self.sent.wait(timeout=.05))
        gate.set()
        self.assertTrue(self.sent.wait(timeout=3))
        self.assertTrue(self.delivery_done.wait(timeout=3))
        self.request(consent, url=OTHER_URL)
        self.deliver.assert_called_once()
        dest, response, deadline = self.deliver.call_args.args
        self.assertEqual(dest, URL)
        self.assertGreater(deadline, time.monotonic())
        self.assertIn("검증 답변", msg(response))
        self.assertIn("3쪽", msg(response))
        self.assertNotIn(USER, json.dumps(response))
        self.assertNotIn("synthetic-token", json.dumps(self.state()))
        self.assertEqual(self.model.call_args.kwargs["mode"], "qwen")

    def test_source_other_user_and_expired_consent_never_trigger_callback_or_model(self):
        offer = self.offer()
        consent = self.choice(offer, r"^AI 답변 받기$")
        if not any("원문 근거" in b["label"] for b in offer["template"]["quickReplies"]):
            offer = self.chat("자세히")
        local = self.request(self.choice(offer, r"원문 근거"))
        self.assertIn("출처", msg(local))
        self.assertFalse(local.get("useCallback"))
        self.offer("synthetic-other")
        self.assertFalse(self.request(consent, user="synthetic-other").get("useCallback"))
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET expires=0 WHERE id=?", (self.store.uid(BOT, USER),))
        self.assertFalse(self.request(consent).get("useCallback"))
        self.deliver.assert_not_called()

    def test_a_changed_selected_notice_cancels_pending_delivery(self):
        consent = self.choice(self.offer(), r"^AI 답변 받기$")
        self.expected_model_calls = 1
        self.assert_ack(self.request(consent))
        self.assertTrue(self.entered.wait(timeout=2))
        menu = self.chat("다른 공고 찾기")
        self.click(self.choice(menu, r"^2번 공고$"))
        self.assertNotEqual(self.state()["id"], SEOUL)
        self.finish_generation()
        self.assertTrue(self.delivery_done.wait(timeout=3))
        self.deliver.assert_not_called()

    def test_result_after_callback_expiry_remains_available_to_poll(self):
        consent = self.choice(self.offer(), r"^AI 답변 받기$")
        self.expected_model_calls = 1
        with patch.object(kakao_callback, "CALLBACK_TTL", 0):
            self.assert_ack(self.request(consent))
        self.finish_generation()
        self.assertTrue(self.delivery_done.wait(timeout=3))
        self.deliver.assert_not_called()
        self.assertIn("검증 답변", msg(self.request(consent)))

    def test_intermediate_schedule_and_detail_never_offer_analysis_or_use_the_incoming_callback(self):
        self.open_seoul()
        detail = self.chat("자세히")
        self.assert_no_ai_offer(detail)
        schedule = self.chat("청약 접수는 언제인가요?")
        self.assert_no_ai_offer(schedule)
        self.assertIn("5쪽", self.visible_text(schedule))
        detail = self.request(self.choice(schedule, r"자세히"))
        self.assert_no_ai_offer(detail)
        self.assertFalse(detail.get("useCallback"))
        self.model.assert_not_called()
        self.deliver.assert_not_called()

    def test_invalid_callback_keeps_polling_and_failed_delivery_is_not_retried(self):
        for accepted_url, expected in (("https://example.invalid/callback", False), (URL, True)):
            with self.subTest(callback=expected):
                user = "synthetic-with-callback" if expected else "synthetic-without-callback"
                consent = self.choice(self.offer(user), r"^AI 답변 받기$")
                self.release.clear()
                self.entered.clear()
                self.accepted = False
                self.expected_model_calls += 1
                ack = self.request(consent, user=user, url=accepted_url)
                self.assertEqual(bool(ack.get("useCallback")), expected)
                self.finish_generation()
                self.assertEqual(self.sent.wait(timeout=2 if expected else .05), expected)
                result = self.request(consent, user=user, url=OTHER_URL)
                self.assertIn("검증 답변", msg(result))
                self.assertEqual(self.deliver.call_count, int(expected))
                self.restart()
                self.request(consent, user=user, url=OTHER_URL)
                self.assertEqual(self.deliver.call_count, int(expected))
