# -*- coding: utf-8 -*-
"""net_log 순수 함수 시험(실제 tcpdump·conntrack 출력 줄 사용, 12-02 네임스페이스 시험에서 채취)."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import net_log as n

Q = "IP 10.42.0.14.60477 > 10.42.0.1.53: 28430+ [1au] A? update.example.test. (60)"
R = "IP 10.42.0.1.53 > 10.42.0.14.60477: 28430* 1/0/1 A 192.168.9.2 (64)"
QAAAA = "IP 10.42.0.14.52534 > 10.42.0.1.53: 56696+ [1au] AAAA? update.example.test. (60)"
RAAAA = "IP 10.42.0.1.53 > 10.42.0.14.52534: 56696* 1/0/1 AAAA ::1 (76)"
REFUSED = "IP 10.42.0.1.53 > 10.42.0.14.37055: 18115 Refused 0/0/1 (50)"
RCNAME = "IP 8.8.8.8.53 > 10.42.0.14.41000: 77 3/0/0 CNAME play.l.google.com., A 142.250.1.1, A 142.250.1.2 (120)"
QPLAIN = "IP 10.42.0.97.41000 > 8.8.8.8.53: 77+ A? play.googleapis.com. (37)"
CT_TCP = ("[DESTROY] ipv4     2 tcp      6 118 TIME_WAIT src=10.42.0.14 dst=192.168.9.2 sport=55534 dport=8000 "
          "packets=8 bytes=544 src=192.168.9.2 dst=192.168.9.1 sport=8000 dport=55534 packets=8 bytes=20079 [ASSURED] delta-time=42")
CT_DNS = ("[DESTROY] ipv4     2 udp      17 25 src=10.42.0.14 dst=10.42.0.1 sport=36410 dport=53 packets=1 bytes=89 "
          "src=10.42.0.1 dst=10.42.0.14 sport=53 dport=36410 packets=1 bytes=83")


class T(unittest.TestCase):
    def test_dns_parse(self):
        self.assertEqual(n.parse_dns(Q), ("q", "10.42.0.14", "60477", "28430", "A", "update.example.test"))
        self.assertEqual(n.parse_dns(R), ("r", "10.42.0.14", "60477", "28430", ["192.168.9.2"]))
        self.assertEqual(n.parse_dns(QAAAA)[4], "AAAA")
        self.assertEqual(n.parse_dns(RAAAA)[4], ["::1"])
        self.assertEqual(n.parse_dns(REFUSED)[4], [])
        self.assertEqual(n.parse_dns(RCNAME)[4], ["142.250.1.1", "142.250.1.2"])
        self.assertEqual(n.parse_dns(QPLAIN)[5], "play.googleapis.com")
        self.assertIsNone(n.parse_dns("listening on eth0, link-type EN10MB"))

    def test_memory(self):
        m = n.DnsMemory(ttl=100)
        m.query("10.42.0.97", "41000", "77", "play.googleapis.com")
        self.assertEqual(m.answer("10.42.0.97", "41000", "77", ["142.250.1.1"], 1000), "play.googleapis.com")
        self.assertEqual(m.name("10.42.0.97", "142.250.1.1", 1050), "play.googleapis.com")
        self.assertEqual(m.name("10.42.0.14", "142.250.1.1", 1050), "play.googleapis.com")   # 다른 기기도 '*'로
        self.assertEqual(m.name("10.42.0.97", "142.250.1.1", 1200), "")                      # TTL 지남
        self.assertIsNone(m.answer("10.42.0.97", "1", "2", ["1.1.1.1"], 1000))                # 짝 없는 답
        m.prune(5000); self.assertEqual(m.map, {})

    def test_ct(self):
        f = n.parse_ct(CT_TCP)
        self.assertEqual((f["src"], f["dst"], f["dport"], f["up"], f["down"], f["nat_ip"], f["secs"], f["proto"]),
                         ("10.42.0.14", "192.168.9.2", "8000", 544, 20079, "192.168.9.1", 42, "tcp"))
        self.assertTrue(n.outbound(f))
        self.assertFalse(n.outbound(n.parse_ct(CT_DNS)))       # Pi로 가는 DNS는 바깥 아님
        self.assertIsNone(n.parse_ct("[NEW] tcp 6 src=1.1.1.1 dst=2.2.2.2"))
        mdns = n.parse_ct("[DESTROY] udp 17 30 src=10.42.0.14 dst=224.0.0.251 sport=5353 dport=5353 packets=3 bytes=300 "
                          "src=224.0.0.251 dst=10.42.0.14 sport=5353 dport=5353 packets=0 bytes=0")
        self.assertFalse(n.outbound(mdns))                      # 12-02 Pi 실측: mDNS가 바깥으로 잡혔던 것
        bc = dict(mdns, dst="255.255.255.255"); self.assertFalse(n.outbound(bc))
        self.assertTrue(n.outbound(dict(mdns, dst="192.168.8.1")))  # 동글 관리 화면은 바깥(회선 쪽)으로 셈
        self.assertEqual(n.link_of("192.168.9.1", {"192.168.9.1": "wlan0"}), "동글/핫스팟")
        self.assertEqual(n.link_of("192.168.8.100", {"192.168.8.100": "eth1"}), "LTE")

    def test_report(self):
        dns = [{"시각": "2026-12-02 02:10:00", "기기": "10.42.0.14", "질의": "play.googleapis.com", "종류": "A"},
               {"시각": "2026-12-02 02:11:00", "기기": "10.42.0.14", "질의": "ota.example.tcl.com", "종류": "A"},
               {"시각": "2026-12-02 03:00:00", "기기": "10.42.0.97", "질의": "clients3.google.com", "종류": "A"}]
        flow = [{"끝난 시각": "2026-12-02 02:20:00", "기기": "10.42.0.14", "상대": "rr1.sn-x.googlevideo.com",
                 "상대 IP": "1.2.3.4", "올림 B": "1000", "내림 B": str(20 * 1024 ** 2)},
                {"끝난 시각": "2026-12-02 02:25:00", "기기": "10.42.0.14", "상대": "", "상대 IP": "5.6.7.8",
                 "올림 B": "500", "내림 B": "2048000"}]
        r = n.report(dns, flow, "10.42.0.14", "12-02")
        self.assertIn("실제 사용 22.0MB", r); self.assertIn("02시", r)
        self.assertIn("sn-x.googlevideo.com", r); self.assertIn("5.6.7.8", r)
        self.assertIn("이름 질의 2번 (02:10~02:11)", r); self.assertNotIn("clients3", r)
        only_q = n.report(dns, [], "10.42.0.97", "12-02")
        self.assertIn("막혔거나", only_q)
        self.assertIn("없음", n.report([], [], None, "12-02"))

    def test_short(self):
        self.assertEqual(n.short_domain("a.b.c.example.com"), "c.example.com")
        self.assertEqual(n.short_domain("play.googleapis.com"), "play.googleapis.com")


if __name__ == "__main__":
    unittest.main()
