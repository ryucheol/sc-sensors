# -*- coding: utf-8 -*-
"""dev_usage 순수 함수 시험: python3 notify/test_dev_usage.py"""
import os, sys, datetime, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dev_usage as du


def dump(up, down):
    def el(d):
        return [{"elem": {"val": {"concat": [ip, ifn]}, "counter": {"packets": 1, "bytes": b}}} for (ip, ifn), b in d.items()]
    return {"nftables": [{"metainfo": {}}, {"table": {"family": "inet", "name": "farmhut_acct"}},
                         {"set": {"name": "up", "elem": el(up)}}, {"set": {"name": "down", "elem": el(down)}},
                         {"set": {"name": "other", "elem": el({("1.1.1.1", "x"): 9})}}]}


def test_parse():
    c = du.parse_dump(dump({("10.42.0.14", "wlan0"): 100}, {("10.42.0.14", "wlan0"): 5000, ("10.42.0.97", "eth1"): 70}))
    assert c == {"up|10.42.0.14|wlan0": 100, "down|10.42.0.14|wlan0": 5000, "down|10.42.0.97|eth1": 70}, c
    assert du.parse_dump({}) == {} and du.parse_dump({"nftables": [{"set": {"name": "up"}}]}) == {}


def test_accumulate_delta_and_reset():
    st = {}
    du.accumulate(st, {"down|10.42.0.14|wlan0": 1000}, "2026-12-01")
    du.accumulate(st, {"down|10.42.0.14|wlan0": 1500, "up|10.42.0.14|wlan0": 20}, "2026-12-01")
    assert st["days"]["2026-12-01"]["10.42.0.14"]["wlan0"] == [20, 1500]
    du.accumulate(st, {"down|10.42.0.14|wlan0": 300}, "2026-12-02")      # 재부팅: 카운터 줄어듦 → 300 전부
    du.accumulate(st, {"down|10.42.0.14|wlan0": 300}, "2026-12-02")      # 변화 없음
    assert st["days"]["2026-12-02"]["10.42.0.14"]["wlan0"] == [0, 300]


def test_keep_days():
    st = {}
    base = datetime.date(2026, 1, 1)
    for i in range(du.KEEP_DAYS + 5):
        du.accumulate(st, {"up|10.42.0.14|eth1": i + 1}, (base + datetime.timedelta(days=i)).isoformat())
    assert len(st["days"]) == du.KEEP_DAYS and "2026-01-01" not in st["days"]


def test_report_month_and_names():
    G = 1024 ** 3
    st = {"days": {"2026-12-01": {"10.42.0.14": {"wlan0": [G // 10, 2 * G]}, "10.42.0.97": {"eth1": [0, 50 * 1024 ** 2]},
                                  "10.42.0.71": {"eth1": [100, 200]}},
                   "2026-12-02": {"10.42.0.14": {"eth1": [0, 300 * 1024 ** 2]}},
                   "2026-11-30": {"10.42.0.14": {"wlan0": [0, 9 * G]}}}}
    today = datetime.date(2026, 12, 2)
    r = du.report(st, "이번달", nm={"10.42.0.14": "TV", "10.42.0.97": "Home Mini"}, today=today)
    lines = r.splitlines()
    assert "2026-12" in lines[0] and lines[1].startswith("TV: 2.39GB"), r
    assert "동글/핫스팟 2.10GB" in lines[1] and "LTE 300MB" in lines[1], r
    assert lines[2].startswith("Home Mini: 50MB") and "10.42.0.71" not in r     # 1MB 미만은 월표에서 생략
    assert lines[-1].startswith("합계:")
    last = du.report(st, "지난달", nm={}, today=today)
    assert "2026-11" in last and "10.42.0.14: 9.00GB" in last, last
    assert "기록 없음" in du.report({}, "오늘", nm={}, today=today)
    t = du.report(st, "오늘", nm={}, today=today)
    assert "12-02" in t and "300MB" in t


def test_names_and_io():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "s.conf")
    open(p, "w").write("# x\ndhcp-host=aa:bb,10.42.0.14,tcl-tv\ndhcp-host=cc:dd,10.42.0.220,rgram\nbad\n")
    n = du.names(p)
    assert n["10.42.0.14"] == "TV" and n["10.42.0.220"] == "rgram" and n["10.42.0.1"].startswith("Pi"), n
    assert list(du.names(os.path.join(d, "none"))) == ["10.42.0.1"]
    j = os.path.join(d, "u.json")
    assert du.load(j) == {}
    du.save({"a": 1}, j)
    assert du.load(j) == {"a": 1}
    assert du.fmt(500) == "0KB" and du.fmt(2048) == "2KB" and du.fmt(5 * 1024 ** 2) == "5MB"


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); print("ok", k)
