#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calendar_sync 순수 함수 테스트. 실행: cd notify && python3 -m unittest test_calendar_sync"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import calendar_sync as cs   # noqa: E402

T = 1_800_000_000


def ev(title, start_min, dur_min=60, all_day=False, i=None):
    s = (T + start_min * 60) * 1000
    return {"title": title, "start": s, "end": s + dur_min * 60000, "allDay": all_day, "id": i or title}


class Cal(unittest.TestCase):
    def test_upcoming(self):
        d = {"events": [ev("영화", 120), ev("지난 일", -120, 60), ev("점심", -10, 60), ev("모레", 30 * 60), ev("휴일", -600, 1440, True)]}
        names = [e["title"] for e in cs.upcoming(d, T)]
        self.assertEqual(names, ["휴일", "점심", "영화"])        # 끝난 것·24시간 넘는 것 빠짐, 종일이 맨 앞

    def test_phrase(self):
        self.assertEqual(cs.phrase("책읽기"), "책읽기 시간입니다.")
        self.assertEqual(cs.phrase("점심 시간"), "점심 시간입니다.")

    def test_due(self):
        d = {"events": [ev("청소", 0.5), ev("영화", 5), ev("휴일", 0, 1440, True), ev("동지집 도착, 희망온도 24도", 0.2),
                        ev("늦게 본 일정", -1)]}
        got = [(round(w), e["title"]) for w, e in cs.due(d, {}, T)]
        self.assertEqual(got, [(0, "늦게 본 일정"), (30, "청소")])  # 1분 안·90초 전까지, 종일·도착 예약은 빼고
        self.assertEqual(cs.due(d, {"청소": T, "늦게 본 일정": T}, T), [])   # 이미 말한 건 다시 안 함


if __name__ == "__main__":
    unittest.main()
