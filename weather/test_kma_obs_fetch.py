import os, tempfile, unittest, importlib.util
# 파일에서 직접 읽음 — test_kma_sync가 sys.modules에 가짜 kma_obs_fetch를 넣기 때문
_spec = importlib.util.spec_from_file_location("kma_obs_fetch_real", os.path.join(os.path.dirname(os.path.abspath(__file__)), "kma_obs_fetch.py"))
k = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(k)


def tok(rn_day="-9.0", sd_tot="-9.0"):
    t = ["-9.0"] * 40
    t[0] = "202612261000"; t[16] = rn_day; t[21] = sd_tot
    return t


class ObsCols(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.p = os.path.join(self.d, "kma_obs.csv")
        with open(self.p, "w", newline="") as f:
            f.write("tm,ta,hm,ws,wd,ca_tot,ss,si,ts,si_133\n2026-12-26 10:00,-5.8,60,3.1,29,6,,,-1,\n")

    def test_upgrade_keeps_rows(self):
        self.assertTrue(k.upgrade_header(self.p))
        hdr, rows = k.read_all(self.p)
        self.assertEqual(hdr, k.COLS); self.assertEqual(rows[0]["ws"], "3.1"); self.assertEqual(rows[0]["rn_day"], "")
        self.assertFalse(k.upgrade_header(self.p))

    def test_fill(self):
        k.upgrade_header(self.p)
        self.assertEqual(k.fill(self.p, {"202612261000": tok("1.5", "3")}), 2)
        _, rows = k.read_all(self.p)
        self.assertEqual(rows[0]["rn_day"], "1.5"); self.assertEqual(rows[0]["sd_tot"], "3"); self.assertEqual(rows[0]["sd_day"], "")

    def test_missing_is_blank(self):
        self.assertEqual(k.val(tok(), 16), "")


if __name__ == "__main__":
    unittest.main()
