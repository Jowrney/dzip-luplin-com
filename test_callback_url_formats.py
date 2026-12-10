import json
import time
import unittest
from unittest.mock import patch

import kakao_callback as callback


class CallbackShapeTests(unittest.TestCase):
    def test_opaque_callback_parts_pass_through_without_reencoding(self):
        host = "bot-api.kakao.com"
        for tail in ("", "/"):
            path = "/v1/bots/!fixture-bot/callback/fixture+!$=:,'()@;%2B%3D%2Ftail" + tail
            with patch.object(callback, "HTTPSConnection") as https:
                conn = https.return_value
                receipt = conn.getresponse.return_value.__enter__.return_value
                receipt.status = 200
                receipt.read.return_value = b'{"status":"SUCCESS"}'
                response = {"version":"2.0","template":{"outputs":[{"simpleText":{"text":"fixture"}}]}}
                self.assertTrue(callback.send_callback("https://" + host + path, response, time.monotonic()+10))
                self.assertEqual(https.call_args.args, (host,))
                self.assertTrue(conn.request.call_args.args[:2] == ("POST", path))

    def test_encoding_controls_and_component_boundaries_are_rejected(self):
        prefix = "https://bot-api.kakao.com/v1/bots/!fixture/callback/"
        invalid = ("", "one/two", "value//", ".", "..", "%2e%2e", "one%2F..%2Ftwo",
                   "fixture%0D", "%250a", "fixture%5c", "fixture#", "bad%", "bad%2", "bad%xy",
                   "fixture?token=%0a", "fixture?token=%5C", "{placeholder}")
        with patch.object(callback, "HTTPSConnection") as https:
            for tail in invalid:
                self.assertFalse(callback.valid_callback_url(prefix+tail))
            https.assert_not_called()

    def test_states_and_diagnostics_do_not_grant_delivery(self):
        self.assertEqual(callback.callback_shape(None), {"status": "missing"})
        self.assertEqual(callback.callback_shape(""), {"status": "missing"})
        self.assertEqual(callback.callback_shape("https://bot-api.kakao.com/callback/fixture"), {"status": "valid"})
        self.assertEqual(callback.callback_shape("https://third-party.example/callback/fixture"), {"status": "other"})
        sample = "https://bot-api-i.kakao.com/v1/bots/fixture-bot/callback/fixture-ticket?fixture-param=fixture-value"
        with patch.object(callback, "HTTPSConnection") as connection:
            self.assertEqual(callback.callback_shape(sample), {"status": "kakao-rejected", "host": "bot-api-i.kakao.com",
                                                              "path": "/v1/bots/*/callback/*", "hasQuery": True})
            self.assertFalse(callback.valid_callback_url(sample))
            connection.assert_not_called()

    def test_opaque_labels_path_positions_query_names_and_values_are_never_returned(self):
        sample = "https://fixture-private.kakao.com/v2/bots/skill/callback/bot/api/v1/fixture-tail/a/b?fixture-name=fixture-value"
        shape = callback.callback_shape(sample)
        self.assertEqual(shape["host"], "*.kakao.com")
        self.assertEqual(shape["path"], "/v2/bots/*/callback/*/*/*/*/…")
        self.assertNotIn("fixture", json.dumps(shape))
        for value in ([], {}, 123, "https://[", "https://private@api.kakao.com/path"):
            self.assertEqual(callback.callback_shape(value), {"status": "other"})


if __name__ == "__main__":
    unittest.main()
