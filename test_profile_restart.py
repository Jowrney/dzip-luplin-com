"""Regression checks for a new age/location introduction during Kakao counseling."""
import unittest

from followups import consume
from profile import extract, new_profile_facts
from test_dialogue import BOT, USER, DialogueFixture, msg


class ProfileParsingTests(unittest.TestCase):
    def test_standalone_age_and_location(self):
        for text, facts in (
            ("35세 서울", {"age": 35, "region": "서울"}),
            ("저는 만 35세, 서울특별시입니다.", {"age": 35, "region": "서울"}),
            ("부산광역시 거주 35살", {"age": 35, "residence": "부산"}),
            ("35세 서울에 살아요", {"age": 35, "residence": "서울"}),
            ("저는 35살이고 서울에 살고 있어요", {"age": 35, "residence": "서울"}),
            ("35세 강원특별자치도 희망", {"age": 35, "region": "강원"}),
        ):
            with self.subTest(text=text):
                self.assertEqual(extract(text), facts)
                self.assertEqual(new_profile_facts(text, "priorityGroup"), facts)
        self.assertEqual(extract("35세 서울 거주, 부산 희망"),
                         {"age": 35, "residence": "서울", "region": "부산"})

    def test_age_or_location_questions_keep_the_current_consultation(self):
        for field, text, expected in (
            ("age", "35세 서울", {"age": 35, "region": "서울"}),
            ("registryAgeAtNotice", "35세 서울", {"age": 35, "region": "서울", "registryAgeAtNotice": 35}),
            ("region", "35세 서울", {"age": 35, "region": "서울"}),
            ("residence", "35세 서울", {"age": 35, "residence": "서울"}),
            ("residence", "서울", {"residence": "서울"}),
        ):
            with self.subTest(field=field, text=text):
                self.assertEqual(new_profile_facts(text, field), {})
                self.assertEqual(consume(field, "", text), (expected, True))
        self.assertEqual(consume("region", "", "35세 서울 거주"), ({"age": 35, "residence": "서울"}, False))
        self.assertEqual(consume("residence", "", "35세 서울 희망"), ({"age": 35, "region": "서울"}, False))
        self.assertNotIn("registryResidencePeriod", consume("registryResidencePeriod", "", "35세 서울 거주")[0])

    def test_other_queries_and_corrections_keep_the_current_consultation(self):
        for text in ("연봉 5000으로 정정", "나이 35세로 수정", "다른 지역", "서울", "35세",
                     "서울 35세대", "120세 서울", "35세 서울 근처 지도 보여줘",
                     "35세 서울의 법적 근거를 알려주세요", "35세 서울 보증금은 얼마"):
            with self.subTest(text=text):
                self.assertEqual(new_profile_facts(text), {})
        for question in ("35세 서울 근처 지도 보여줘", "35세 서울의 법적 근거를 알려주세요", "35세 서울 보증금은 얼마"):
            self.assertEqual(consume("priorityGroup", "", question), ({}, False))
        self.assertEqual(consume("priorityGroup", "", "연봉 5000으로 정정")[0], {"income": 5000})
        self.assertEqual(consume("priorityGroup", "", "나이 35세로 수정")[0], {"age": 35})


class ProfileTurnTests(DialogueFixture):
    def test_first_message_with_age_and_desired_region_opens_a_list(self):
        self.chat("35세 서울")
        self.assertEqual(self.state()["profile"], {"age": 35, "region": "서울"})
        self.assertTrue(self.state()["menu"])
        self.assertFalse(self.state().get("pending"))
        answer = self.chat("35세 서울 거주", user="explicit-residence")
        state = self.state("explicit-residence")
        self.assertEqual(state["profile"], {"age": 35, "residence": "서울"})
        self.assertEqual(state["pending"], "region")
        self.assertIn("어느 지역", msg(answer))

    def test_compact_answer_to_age_question_keeps_current_notice_and_other_facts(self):
        self.open_seoul()
        state = self.state()
        selected = state["id"]
        del state["profile"]["age"]
        state.update(pendingField="age", follow="공고일 기준 만 나이가 어떻게 되시나요?")
        self.store.save(self.store.uid(BOT, USER), state)
        self.chat("35세 서울")
        state = self.state()
        self.assertEqual(state["id"], selected)
        self.assertEqual(state["profile"]["age"], 35)
        self.assertEqual(state["profile"]["marriage"], "미혼")

    def test_new_introduction_discards_previous_notice_and_its_facts(self):
        self.open_seoul()
        state = self.state()
        state["profile"]["home"] = "무주택"
        state["assessment"].update(priorityGroup="해당 없음", residentStatus="일반 내국인")
        state.update(pendingField="combinedCount", follow="본인과 부모는 몇 명인가요?")
        self.store.save(self.store.uid(BOT, USER), state)
        answer = self.chat("35세 서울")
        state = self.state()
        self.assertEqual(state["profile"], {"age": 35, "region": "서울"})
        self.assertFalse(state.get("assessment"))
        self.assertFalse(state.get("id"))
        self.assertTrue(state.get("menu"))
        self.assertNotRegex(msg(answer), r"무주택이라고|해당하지 않는다고|내국인")


if __name__ == "__main__":
    unittest.main()
