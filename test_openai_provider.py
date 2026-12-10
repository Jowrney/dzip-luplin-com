"""Exercise the actual provider and citation checks with in-memory HTTP responses."""
import io
import json
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import models


MODEL = "gpt-6.2-sol"
LINE = "청약 신청은 인터넷으로 할 수 있습니다."
ANSWER = {"action": "answer", "decision": "확인필요", "claims": [{"text": LINE, "refs": ["L1"]}],
          "followUp": "접수 일정도 확인하시겠어요?"}


def api_response(text, **overrides):
    message = {"type": "message", "role": "assistant", "status": "completed",
               "content": [{"type": "output_text", "text": text}]}
    usage = {"input_tokens": 35, "output_tokens": 21, "input_tokens_details": {"cached_tokens": 3},
             "output_tokens_details": {"reasoning_tokens": 8}}
    return {"model": MODEL, "status": "completed", "output": [message], "usage": usage, **overrides}


def http_body(obj):
    return io.BytesIO(json.dumps(obj, ensure_ascii=False).encode())


class OpenAIProviderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"DZIP_OPENAI_MODEL": MODEL, "DZIP_OPENAI_REASONING_EFFORT": "high",
                                                  "DZIP_QWEN_MODEL": "qwen4-max", "DZIP_ENABLE_SOL": "0",
                                                  "DZIP_QWEN_ENDPOINT": "https://example.invalid/v1/chat/completions"}))
        self.keys = self.enterContext(patch.object(models, "secret", side_effect=lambda env, target: {
            "OPENAI_API_KEY": "fixture-openai", "QWEN_API_KEY": "fixture-qwen"}[env]))
        self.opener = self.enterContext(patch.object(models.urllib.request, "build_opener")).return_value
        self.sol = self.enterContext(patch.object(models, "Sol", side_effect=AssertionError("Unexpected Hermes call")))
        self.page = SimpleNamespace(records=[SimpleNamespace(key="L1", text=LINE)], url="original.pdf#page=5",
                                    citation=lambda: {"label": "공고문 5쪽", "url": "original.pdf#page=5"})

    def execute(self):
        return models.execute("openai", {"L1": (LINE, self.page)}, {"notice": "가상 공고"},
                              None, "fixture", None, "청약 신청", {})

    def test_without_either_key_compare_stops_before_retrieval_or_transmission(self):
        for missing in ("OPENAI_API_KEY", "QWEN_API_KEY"):
            with self.subTest(missing=missing), patch.object(models, "active") as corpus:
                self.keys.side_effect = lambda env, target: None if env == missing else "fixture"
                with self.assertRaises(models.ModelError):
                    list(models.analyze("fixture", "청약 신청", {}, datetime.now(timezone.utc), mode="api_compare"))
                corpus.assert_not_called()
                self.opener.open.assert_not_called()

    def test_default_model_and_effort_and_explicit_model_selection(self):
        with patch.dict(os.environ, {}, clear=True):
            provider = models.OpenAIResponses()
            self.assertEqual((provider.model, provider.effort), (MODEL, "high"))
        with patch.dict(os.environ, {"DZIP_OPENAI_MODEL": "gpt-test-model", "DZIP_OPENAI_REASONING_EFFORT": "low"}):
            provider = models.OpenAIResponses()
            self.opener.open.return_value = http_body(api_response(json.dumps(ANSWER), model="gpt-test-model"))
            provider.turn("JSON")
            request = json.loads(self.opener.open.call_args.args[0].data)
            self.assertEqual((request["model"], request["reasoning"]["effort"]), ("gpt-test-model", "low"))

    def test_compare_rejects_missing_or_insecure_qwen_endpoint_before_charging_either_provider(self):
        for endpoint in ("", "http://example.invalid/chat", "https://user:pass@example.invalid/chat"):
            with self.subTest(endpoint=endpoint), patch.object(models, "qwen_endpoint", return_value=endpoint):
                with self.assertRaises(models.ModelError):
                    list(models.analyze("fixture", "청약 신청", {}, datetime.now(timezone.utc), mode="api_compare"))
                self.opener.open.assert_not_called()

    def test_invalid_citation_is_repaired_and_both_response_usages_are_counted(self):
        fabricated = {**ANSWER, "claims": [{"text": "해당하지 않는 인용", "refs": ["L1"]}]}
        first = api_response(json.dumps(fabricated))
        second = api_response(json.dumps(ANSWER))
        second["output"].insert(0, {"type": "message", "role": "assistant", "phase": "commentary",
                                    "content": [{"type": "output_text", "text": "진행 안내"}]})
        second["model"] = MODEL + "-2026-12-01"
        self.opener.open.side_effect = [http_body(first), http_body(second)]
        result = self.execute()
        self.assertEqual(result["status"], "검증 완료")
        self.assertEqual(result["sources"], [self.page.citation()])
        self.assertEqual((result["provider"], result["model"], result["effort"]), ("openai", second["model"], "high"))
        self.assertEqual(result["calls"], 2)
        self.assertTrue(result["generated"])
        self.assertGreaterEqual(result["modelMs"], 0)
        self.assertEqual(result["usage"], {"inputTokens": 70, "outputTokens": 42, "cachedInputTokens": 6,
                                           "reasoningOutputTokens": 16})
        requests = [call.args[0] for call in self.opener.open.call_args_list]
        for request in requests:
            self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture-openai")
            body = json.loads(request.data)
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(body["reasoning"], {"effort": "high"})
            self.assertFalse(body["store"])
            self.assertEqual(body["tools"], [])
            self.assertNotIn("fixture-openai", str(body))
        self.assertIn("correction", json.loads(json.loads(requests[1].data)["input"]))

    def test_usage_without_final_text_does_not_claim_an_answer(self):
        for status, output in (("incomplete", []), ("completed", [{"type": "reasoning"}]),
                               ("completed", [{"type": "message", "role": "assistant", "content": [
                                   {"type": "refusal", "refusal": "private fixture content"}]}])):
            with self.subTest(status=status, output=output):
                self.opener.open.return_value = http_body(api_response("", status=status, output=output))
                result = self.execute()
                self.assertFalse(result["generated"])
                self.assertNotIn("text", result)
                self.assertNotEqual(result["status"], "검증 완료")
                self.assertEqual(result["usage"]["outputTokens"], 21)
                self.assertNotIn("private fixture content", str(result))

    def test_missing_usage_does_not_guess_a_multi_turn_total(self):
        self.opener.open.side_effect = [http_body(api_response("{}", usage=None)),
                                        http_body(api_response(json.dumps(ANSWER)))]
        result = self.execute()
        self.assertEqual(result["status"], "검증 완료")
        self.assertIsNone(result["usage"])

    def test_one_call_budget_keeps_local_evidence_on_lookup_or_invalid_answer(self):
        local = {"sources": [self.page.citation()], "text": LINE}
        self.enterContext(patch.object(models, "active", return_value=SimpleNamespace(notices={"fixture": {"title": "공고"}})))
        self.enterContext(patch.object(models, "consult", return_value=(local, [self.page])))
        self.enterContext(patch.object(models, "law_search", return_value=({"version": None}, [], [])))
        search = self.enterContext(patch.object(models, "lookup"))
        for initial in ({"action": "lookup", "queries": ["접수 일정"]}, {"action": "answer"}):
            with self.subTest(initial=initial):
                self.opener.open.reset_mock()
                self.opener.open.return_value = http_body(api_response(json.dumps(initial)))
                evidence, result = models.analyze("fixture", "신청", {}, datetime.now(timezone.utc),
                                                 mode="openai", max_calls=1)
                self.assertEqual(evidence["answer"], local)
                outcome = result["models"][0]
                self.assertEqual(outcome["calls"], 1)
                self.assertNotIn("text", outcome)
                self.assertEqual(outcome["decision"], "확인필요")
                self.opener.open.assert_called_once()
                search.assert_not_called()

    def test_call_limit_rejects_non_integers_and_values_outside_one_to_five(self):
        for value in (0, 6, True, 1.0, "1", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                list(models.analyze("fixture", "신청", {}, datetime.now(timezone.utc), mode="openai", max_calls=value))
            with self.subTest(value=value), self.assertRaises(ValueError):
                models.execute("openai", {}, {}, None, "fixture", None, "신청", {}, max_calls=value)
        self.opener.open.assert_not_called()

    def test_http_errors_and_other_model_responses_never_become_verified_answers(self):
        self.opener.open.side_effect = HTTPError(models.OPENAI_RESPONSES, 429, "private error", {},
                                                 io.BytesIO(b"private upstream content"))
        result = self.execute()
        self.assertEqual(result["status"], "OpenAI API HTTP 429")
        self.assertFalse(result["generated"])
        self.assertNotIn("private", str(result))
        self.opener.open.side_effect = None
        self.opener.open.return_value = http_body(api_response(json.dumps(ANSWER), model="other-model"))
        self.assertNotIn("text", self.execute())

    def test_api_compare_calls_both_keyed_providers_in_order_and_keeps_legacy_compare_separate(self):
        def network(request, timeout):
            if request.full_url == models.OPENAI_RESPONSES:
                return http_body(api_response(json.dumps(ANSWER)))
            self.assertEqual(request.get_header("Authorization"), "Bearer fixture-qwen")
            return http_body({"model": "qwen4-max", "choices": [{"finish_reason": "stop",
                              "message": {"content": json.dumps(ANSWER)}}],
                              "usage": {"prompt_tokens": 25, "completion_tokens": 12}})

        self.opener.open.side_effect = network
        self.enterContext(patch.object(models, "active", return_value=SimpleNamespace(notices={"fixture": {"title": "공고"}})))
        self.enterContext(patch.object(models, "consult", return_value=({}, [self.page])))
        self.enterContext(patch.object(models, "law_search", return_value=({"version": None}, [], [])))
        args = ("fixture", "청약 신청", {}, datetime.now(timezone.utc))
        result = list(models.analyze(*args, mode="api_compare"))[-1]["models"]
        self.assertEqual([r["provider"] for r in result], ["openai", "qwen"])
        self.assertEqual([r["status"] for r in result], ["검증 완료", "검증 완료"])
        self.sol.assert_not_called()
        self.assertIsNone(models.available("openai"))
        self.assertIsNotNone(models.available("compare"))
        self.assertIsNotNone(models.available("unknown"))
        self.sol.side_effect = None
        legacy = MagicMock(status={"model": MODEL, "effort": "high"}, usage=None)
        legacy.__enter__.return_value = legacy
        legacy.turn.return_value = json.dumps(ANSWER)
        self.sol.return_value = legacy
        with patch.dict(os.environ, {"DZIP_ENABLE_SOL": "1"}):
            result = list(models.analyze(*args, mode="compare"))[-1]["models"]
        self.assertEqual([r["provider"] for r in result], ["sol", "qwen"])
        self.sol.assert_called_once()

        def one_provider_down(request, timeout):
            if request.full_url == models.OPENAI_RESPONSES:
                raise HTTPError(request.full_url, 503, "", {}, io.BytesIO())
            return network(request, timeout)

        self.opener.open.side_effect = one_provider_down
        result = list(models.analyze(*args, mode="api_compare"))[-1]["models"]
        self.assertEqual(result[0]["status"], "OpenAI API HTTP 503")
        self.assertEqual(result[1]["sources"], [self.page.citation()])


if __name__ == "__main__":
    unittest.main()
