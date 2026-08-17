# -*- coding: utf-8 -*-
"""verify_usage.py 单元测试：逐日/逐小时核对逻辑与小时级行提取。

运行: python -m unittest tests.test_verify -v
"""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import calc  # noqa: E402
import verify_usage as vu  # noqa: E402

AMOUNT_HOURLY = (
    "user_id,start_time_iso,end_time_iso,model,api_key_name,api_key,type,price,amount\n"
    "u1,2026-08-17T00:00:00+08:00,2026-08-18T00:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "input_cache_hit_tokens,0.00000002,1000000\n"   # 日级行：应被忽略
    "u1,2026-08-17T09:00:00+08:00,2026-08-17T10:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "input_cache_hit_tokens,0.0000001,1000000\n"
    "u1,2026-08-17T09:00:00+08:00,2026-08-17T10:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "output_tokens,0.000009,10000\n"
    "u1,2026-08-17T22:00:00+08:00,2026-08-17T23:00:00+08:00,deepseek-v4-pro,k1,sk-a***,"
    "input_cache_miss_tokens,0.0000045,200000\n"
)

COST_HOURLY = (
    "user_id,start_time_iso,end_time_iso,model,wallet_type,cost,currency\n"
    "u1,2026-08-17T00:00:00+08:00,2026-08-18T00:00:00+08:00,deepseek-v4-flash,Paid,1.2345,CNY\n"  # 日级行：忽略
    "u1,2026-08-17T09:00:00+08:00,2026-08-17T10:00:00+08:00,deepseek-v4-flash,Paid,0.19,CNY\n"
    "u1,2026-08-17T22:00:00+08:00,2026-08-17T23:00:00+08:00,deepseek-v4-pro,Paid,0.9,CNY\n"
)


class TestBoundary(unittest.TestCase):
    def test_boundary_date(self):
        pricing = calc.load_pricing()
        self.assertEqual(vu.boundary_date(pricing), "2026-08-17")
        self.assertEqual(vu.boundary_date({}), "2026-08-17")  # 兜底默认值


class TestCheckDay(unittest.TestCase):
    def setUp(self):
        self.cur = calc.load_pricing()["currencies"]["CNY"]
        self.tokens = {"input_cache_hit": 10_000_000, "input_cache_miss": 1_000_000, "output": 500_000}

    def test_pre_boundary_exact_match(self):
        old, lo, hi = vu.day_estimates(self.cur, "deepseek-v4-flash", self.tokens)
        r = vu.check_day("2026-08-16", "deepseek-v4-flash", self.tokens, old, self.cur, "2026-08-17")
        self.assertEqual(r["status"], "ok")
        self.assertAlmostEqual(r["diff"], 0.0, places=6)
        # 8/16 这一天，平台还是按旧价计费
        self.assertAlmostEqual(r["old"], 10_000_000 / 1e6 * 0.02 + 1_000_000 / 1e6 * 1.0 + 500_000 / 1e6 * 2.0)

    def test_pre_boundary_mismatch(self):
        old, _, _ = vu.day_estimates(self.cur, "deepseek-v4-flash", self.tokens)
        r = vu.check_day("2026-08-16", "deepseek-v4-flash", self.tokens, old + 1.0, self.cur, "2026-08-17")
        self.assertEqual(r["status"], "fail")

    def test_post_boundary_in_band(self):
        _, lo, hi = vu.day_estimates(self.cur, "deepseek-v4-flash", self.tokens)
        for cost in (lo, (lo + hi) / 2, hi):
            r = vu.check_day("2026-08-17", "deepseek-v4-flash", self.tokens, cost, self.cur, "2026-08-17")
            self.assertEqual(r["status"], "ok_band", f"cost={cost} 应落在区间内")

    def test_post_boundary_out_of_band(self):
        _, lo, hi = vu.day_estimates(self.cur, "deepseek-v4-flash", self.tokens)
        for cost in (lo - 0.01, hi + 0.01):
            r = vu.check_day("2026-08-17", "deepseek-v4-flash", self.tokens, cost, self.cur, "2026-08-17")
            self.assertEqual(r["status"], "fail", f"cost={cost} 应超出区间")

    def test_no_cost_skipped(self):
        r = vu.check_day("2026-08-17", "deepseek-v4-flash", self.tokens, None, self.cur, "2026-08-17")
        self.assertEqual(r["status"], "skip")


class TestCheckHour(unittest.TestCase):
    def setUp(self):
        self.cur = calc.load_pricing()["currencies"]["CNY"]
        self.tokens = {"input_cache_hit": 1_000_000, "input_cache_miss": 0, "output": 10_000}

    def test_peak_hour(self):
        # 9 点 = 高峰：flash 命中 0.10 / 输出 9.0 元每百万
        est = 1_000_000 / 1e6 * 0.10 + 10_000 / 1e6 * 9.0
        r = vu.check_hour("2026-08-17", 9, "deepseek-v4-flash", self.tokens, est, self.cur)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["period"], "高峰")
        self.assertAlmostEqual(r["diff"], 0.0, places=6)

    def test_off_peak_hour(self):
        # 22 点 = 低谷：flash 命中 0.05 / 输出 4.5
        est = 1_000_000 / 1e6 * 0.05 + 10_000 / 1e6 * 4.5
        r = vu.check_hour("2026-08-17", 22, "deepseek-v4-flash", self.tokens, est, self.cur)
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["period"], "低谷")

    def test_mismatch(self):
        r = vu.check_hour("2026-08-17", 9, "deepseek-v4-flash", self.tokens, 99.0, self.cur)
        self.assertEqual(r["status"], "fail")


class TestHourRows(unittest.TestCase):
    def test_collect_hour_rows(self):
        ht, hc = vu.collect_hour_rows(AMOUNT_HOURLY, COST_HOURLY)
        self.assertEqual(sorted(ht), [
            ("2026-08-17", 9, "deepseek-v4-flash"),
            ("2026-08-17", 22, "deepseek-v4-pro"),
        ])
        self.assertEqual(ht[("2026-08-17", 9, "deepseek-v4-flash")]["input_cache_hit"], 1_000_000)
        self.assertEqual(ht[("2026-08-17", 9, "deepseek-v4-flash")]["output"], 10_000)
        self.assertEqual(ht[("2026-08-17", 22, "deepseek-v4-pro")]["input_cache_miss"], 200_000)
        # 日级行（00:00 起）被忽略
        self.assertNotIn(("2026-08-17", 0, "deepseek-v4-flash"), ht)
        self.assertAlmostEqual(hc[("2026-08-17", 9, "deepseek-v4-flash")], 0.19)
        self.assertAlmostEqual(hc[("2026-08-17", 22, "deepseek-v4-pro")], 0.9)

    def test_merge_hour_maps(self):
        ht1, hc1 = vu.collect_hour_rows(AMOUNT_HOURLY, COST_HOURLY)
        ht2, hc2 = vu.collect_hour_rows(AMOUNT_HOURLY, COST_HOURLY)
        vu.merge_hour_maps(ht1, ht2)
        vu.merge_hour_maps(hc1, hc2, is_cost=True)
        self.assertEqual(ht1[("2026-08-17", 9, "deepseek-v4-flash")]["input_cache_hit"], 2_000_000)
        self.assertAlmostEqual(hc1[("2026-08-17", 9, "deepseek-v4-flash")], 0.38)


if __name__ == "__main__":
    unittest.main()
