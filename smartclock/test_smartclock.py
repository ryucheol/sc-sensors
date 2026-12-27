# -*- coding: utf-8 -*-
"""여러 컴퓨터가 같은 시계를 갱신할 때의 겹침 방지·글꼴 테스트.  실행: cd smartclock && python3 -m unittest test_smartclock"""
import os, sys, unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import smartclock_push as sp

NOW = datetime(2026, 11, 25, 21, 30)


def info(*names):
    return {"files": [{"name": n, "size": 1, "enabled": True} for n in names] + [{"name": "girl.jpg", "size": 1}]}


class Coordination(unittest.TestCase):
    def test_parse_names_old_and_new(self):
        f = sp.clock_files(info("sc_1125_2127_abcdef.jpg", "sc_1125_2100.jpg"), NOW)
        self.assertEqual([(n, h) for n, _, h in f], [("sc_1125_2127_abcdef.jpg", "abcdef"), ("sc_1125_2100.jpg", None)])
        self.assertEqual(f[0][1], datetime(2026, 11, 25, 21, 27))

    def test_year_rollover(self):
        f = sp.clock_files(info("sc_1231_2358_abcdef.jpg"), datetime(2027, 1, 1, 0, 1))
        self.assertEqual(f[0][1].year, 2026)

    def test_recent_upload_by_other_machine_skips(self):
        f = sp.clock_files(info("sc_1125_2127_abcdef.jpg"), NOW)
        self.assertIn("분 전", sp.skip_reason(f, "123456", NOW))

    def test_same_picture_skips_even_if_old(self):
        f = sp.clock_files(info("sc_1125_1900_123456.jpg"), NOW)
        self.assertIn("같은 그림", sp.skip_reason(f, "123456", NOW))

    def test_old_different_picture_uploads(self):
        f = sp.clock_files(info("sc_1125_2120_abcdef.jpg"), NOW)
        self.assertIsNone(sp.skip_reason(f, "123456", NOW))

    def test_unreachable_clock_is_quiet(self):
        state = sp.STATE.read_text(encoding="utf-8") if sp.STATE.exists() else None
        try:
            img = sp.render_text("시험", ["한글"])
            sp.push("127.0.0.1:9", img, force=True)   # 닫힌 포트 → 예외 없이 한 줄만
        finally:
            if state is None and sp.STATE.exists():
                sp.STATE.unlink()


class Fonts(unittest.TestCase):
    def test_korean_font_found(self):
        f = sp.font(20)
        self.assertGreater(f.getlength("농막"), 10)


class Backfill(unittest.TestCase):
    """꺼져 있던 동안의 그래프 빈 곳을 농막 Pi 기록으로 채우기."""
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.old, sp.HIST = sp.HIST, Path(self.tmp.name) / "hist.json"
        self.d = {"updated": NOW, "rooms": [("다락", 5.0, 50), ("1층", 4.0, 50), ("바깥", 1.0, 60)]}
        self.calls = 0

    def tearDown(self):
        sp.HIST = self.old
        self.tmp.cleanup()

    def series(self):
        self.calls += 1
        pts = [[(NOW - timedelta(minutes=5 * i)).isoformat(), 9.0] for i in range(288, 0, -1)]
        return {k: list(pts) for k in ("1층", "다락", "바깥")}

    def test_fills_gap_once_and_keeps_own_values(self):
        h = sp.local_hist(self.d, now=NOW, fetch=self.series)
        self.assertEqual(len(h["다락"]), 289)
        self.assertEqual(h["다락"][-1], (NOW, 5.0))
        sp.local_hist(self.d, now=NOW + timedelta(hours=2), fetch=self.series)   # 다시 비면 또 가져옴
        self.assertEqual(self.calls, 2)

    def test_no_fetch_without_gap(self):
        sp.local_hist(self.d, now=NOW, fetch=self.series)
        sp.local_hist(self.d, now=NOW + timedelta(minutes=5), fetch=self.series)
        self.assertEqual(self.calls, 1)
        self.assertFalse(sp.has_gap(self.series()["다락"], NOW))

    def test_failure_keeps_going_and_waits_an_hour(self):
        def bad():
            self.calls += 1
            raise OSError("닿지 않음")
        for m in (0, 5, 61):
            h = sp.local_hist(self.d, now=NOW + timedelta(minutes=m), fetch=bad)
        self.assertEqual(self.calls, 2)
        self.assertEqual(h["1층"], [(NOW, 4.0)])


if __name__ == "__main__":
    unittest.main()
