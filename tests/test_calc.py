# -*- coding: utf-8 -*-
"""calc.py 单元测试：平台导出文件解析、多源合并、模型筛选与分开/合并计算。

运行: python -m unittest tests.test_calc -v
"""
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import calc  # noqa: E402

# 合成数据（不含任何真实账户信息）
AMOUNT_DAILY = (
    "user_id,start_time_iso,end_time_iso,model,api_key_name,api_key,type,price,amount\n"
    "u1,2026-06-02T00:00:00+08:00,2026-06-03T00:00:00+08:00,deepseek-v4-pro,k1,sk-a***,"
    "input_cache_hit_tokens,0.000000025,12000000\n"
    "u1,2026-06-02T00:00:00+08:00,2026-06-03T00:00:00+08:00,deepseek-v4-pro,k1,sk-a***,"
    "input_cache_miss_tokens,0.000003,300000\n"
    "u1,2026-06-02T00:00:00+08:00,2026-06-03T00:00:00+08:00,deepseek-v4-pro,k1,sk-a***,"
    "output_tokens,0.000006,100000\n"
    "u1,2026-06-02T00:00:00+08:00,2026-06-03T00:00:00+08:00,deepseek-v4-pro,k1,sk-a***,"
    "request_count,,164\n"
    "u1,2026-06-04T00:00:00+08:00,2026-06-05T00:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "input_cache_hit_tokens,0.00000002,2000000\n"
    "u1,2026-06-04T00:00:00+08:00,2026-06-05T00:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "input_cache_miss_tokens,0.000001,40000\n"
    "u1,2026-06-04T00:00:00+08:00,2026-06-05T00:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "output_tokens,0.000002,5000\n"
)

AMOUNT_INTRADAY = (
    "user_id,start_time_iso,end_time_iso,model,api_key_name,api_key,type,price,amount\n"
    "u1,2026-08-17T09:00:00+08:00,2026-08-17T10:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "input_cache_hit_tokens,0.0000001,1000000\n"
    "u1,2026-08-17T09:00:00+08:00,2026-08-17T10:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "output_tokens,0.000009,10000\n"
    "u1,2026-08-17T22:00:00+08:00,2026-08-17T23:00:00+08:00,deepseek-v4-flash,k1,sk-a***,"
    "input_cache_miss_tokens,0.0000015,200000\n"
)

COST_CSV = (
    "user_id,start_time_iso,end_time_iso,model,wallet_type,cost,currency\n"
    "u1,2026-06-02T00:00:00+08:00,2026-06-03T00:00:00+08:00,deepseek-v4-pro,Paid,1.5,CNY\n"
    "u1,2026-06-04T00:00:00+08:00,2026-06-05T00:00:00+08:00,deepseek-v4-flash,Paid,0.05,CNY\n"
)

USAGE_JSON = {
    "currency": "CNY",
    "models": {
        "deepseek-v4-flash": {"input_cache_hit": 10_000_000, "input_cache_miss": 2_000_000, "output": 1_000_000,
                              "actual_cost": 3.0},
        "deepseek-v4-pro": {"input_cache_hit": 5_000_000, "input_cache_miss": 500_000, "output": 250_000,
                            "actual_cost": 2.0},
    },
}


class TestExportParsing(unittest.TestCase):
    def test_parse_export_csvs_daily(self):
        doc = calc.parse_export_csvs(AMOUNT_DAILY, COST_CSV)
        self.assertEqual(doc["currency"], "CNY")
        pro = doc["models"]["deepseek-v4-pro"]
        self.assertEqual(pro["input_cache_hit"], 12_000_000)
        self.assertEqual(pro["input_cache_miss"], 300_000)
        self.assertEqual(pro["output"], 100_000)
        self.assertAlmostEqual(pro["actual_cost"], 1.5)
        self.assertNotIn("hourly", pro, "日级导出不应生成 hourly")
        flash = doc["models"]["deepseek-v4-flash"]
        self.assertEqual(flash["input_cache_hit"], 2_000_000)
        self.assertEqual(flash["input_cache_miss"], 40_000)
        self.assertEqual(flash["output"], 5_000)
        self.assertAlmostEqual(flash["actual_cost"], 0.05)
        self.assertEqual(sorted(doc["daily"]), ["2026-06-02", "2026-06-04"])
        self.assertAlmostEqual(doc["daily"]["2026-06-02"]["deepseek-v4-pro"]["cost"], 1.5)

    def test_parse_export_csvs_intraday_hourly(self):
        doc = calc.parse_export_csvs(AMOUNT_INTRADAY, "")
        flash = doc["models"]["deepseek-v4-flash"]
        self.assertIn("hourly", flash, "小时级导出应生成 hourly")
        self.assertEqual(flash["hourly"]["9"]["input_cache_hit"], 1_000_000)
        self.assertEqual(flash["hourly"]["9"]["output"], 10_000)
        self.assertEqual(flash["hourly"]["22"]["input_cache_miss"], 200_000)
        # 时段精确：9 点高峰、22 点低谷
        pricing = calc.load_pricing()
        r = calc.compute(doc, pricing, "CNY", only=["flash"])
        ex = r["models"]["deepseek-v4-flash"]["new_cost"]["exact"]
        self.assertAlmostEqual(ex["input_cache_hit"], 1_000_000 / 1e6 * 0.10)   # 高峰命中价
        self.assertAlmostEqual(ex["output"], 10_000 / 1e6 * 9.0)                # 高峰输出价
        self.assertAlmostEqual(ex["input_cache_miss"], 200_000 / 1e6 * 1.5)     # 低谷未命中价

    def test_parse_export_zip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("amount-2026-06-01_2026-06-30.csv", AMOUNT_DAILY)
            zf.writestr("cost-2026-06-01_2026-06-30.csv", COST_CSV)
        doc = calc.parse_export_zip(buf.getvalue(), source="test.zip")
        self.assertEqual(doc["models"]["deepseek-v4-pro"]["input_cache_hit"], 12_000_000)
        self.assertAlmostEqual(doc["models"]["deepseek-v4-pro"]["actual_cost"], 1.5)
        self.assertEqual(doc["source"], "test.zip")
        self.assertEqual(doc["files"], ["test.zip"])

    def test_parse_export_zip_bad(self):
        with self.assertRaises(ValueError):
            calc.parse_export_zip(b"not a zip")

    def test_load_usage_input_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("amount-2026-06-01_2026-06-30.csv", AMOUNT_DAILY)
                zf.writestr("cost-2026-06-01_2026-06-30.csv", COST_CSV)
            (root / "usage_data_2026-06-01_2026-06-30.zip").write_bytes(buf.getvalue())
            doc = calc.load_usage_input(root)
            self.assertEqual(doc["models"]["deepseek-v4-flash"]["output"], 5_000)
            self.assertAlmostEqual(doc["models"]["deepseek-v4-pro"]["actual_cost"], 1.5)

    def test_load_usage_input_json(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "usage.json"
            p.write_text(json.dumps(USAGE_JSON), encoding="utf-8")
            doc = calc.load_usage_input(p)
            self.assertEqual(doc["models"]["deepseek-v4-pro"]["input_cache_hit"], 5_000_000)


class TestMerging(unittest.TestCase):
    def test_merge_usage_docs(self):
        a = calc.parse_export_csvs(AMOUNT_DAILY, "")
        b = calc.parse_export_csvs(AMOUNT_INTRADAY, "")
        merged = calc.merge_usage_docs([a, b])
        flash = merged["models"]["deepseek-v4-flash"]
        self.assertEqual(flash["input_cache_hit"], 2_000_000 + 1_000_000)
        self.assertEqual(flash["input_cache_miss"], 40_000 + 200_000)
        self.assertEqual(flash["output"], 5_000 + 10_000)
        self.assertIn("hourly", flash, "合并后应保留小时级明细")
        pro = merged["models"]["deepseek-v4-pro"]
        self.assertEqual(pro["input_cache_hit"], 12_000_000)
        self.assertEqual(merged["currency"], "CNY")

    def test_merge_flattens_monthly_daily(self):
        a = {"currency": "CNY", "models": {}, "daily": {"2026-06": {"2026-06-02": {
            "deepseek-v4-pro": {"input_cache_hit": 1, "input_cache_miss": 0, "output": 0, "cost": 0.1}}}}}
        merged = calc.merge_usage_docs([a])
        self.assertIn("2026-06-02", merged["daily"])
        self.assertNotIn("2026-06", merged["daily"])


class TestCompute(unittest.TestCase):
    def setUp(self):
        self.pricing = calc.load_pricing()

    def test_aliases(self):
        aliases = self.pricing["aliases"]
        self.assertEqual(calc.normalize_model("flash", aliases), "deepseek-v4-flash")
        self.assertEqual(calc.normalize_model("pro", aliases), "deepseek-v4-pro")
        self.assertEqual(calc.normalize_model("deepseek-chat", aliases), "deepseek-v4-flash")
        self.assertEqual(calc.normalize_model("deepseek-v4-flash", aliases), "deepseek-v4-flash")

    def test_combined_matches_sum_of_splits(self):
        combined = calc.compute(USAGE_JSON, self.pricing, "CNY")
        flash_only = calc.compute(USAGE_JSON, self.pricing, "CNY", only=["flash"])
        pro_only = calc.compute(USAGE_JSON, self.pricing, "CNY", only=["pro"])
        self.assertEqual(sorted(combined["models"]), ["deepseek-v4-flash", "deepseek-v4-pro"])
        self.assertEqual(sorted(flash_only["models"]), ["deepseek-v4-flash"])
        self.assertEqual(sorted(pro_only["models"]), ["deepseek-v4-pro"])
        for c in calc.COMPONENTS:
            self.assertEqual(combined["totals"]["old"][c],
                             flash_only["totals"]["old"][c] + pro_only["totals"]["old"][c])
            self.assertAlmostEqual(combined["totals"]["new"]["off_peak"][c],
                                   flash_only["totals"]["new"]["off_peak"][c] + pro_only["totals"]["new"]["off_peak"][c])
        self.assertAlmostEqual(combined["totals"]["actual_cost"], 5.0)

    def test_model_filter_and_missing(self):
        r = calc.compute(USAGE_JSON, self.pricing, "CNY", only=["flash", "deepseek-v4-nonexist"])
        self.assertEqual(sorted(r["models"]), ["deepseek-v4-flash"])
        self.assertIn("deepseek-v4-nonexist", r["missing_models"])
        # 无价格的未知模型：不进模型明细，也不进 unpriced
        self.assertNotIn("deepseek-v4-nonexist", r["unpriced_models"])

        # 有价格的缺失模型：以 0 用量计入，便于看到「该模型没有用量」
        usage_no_pro = {"currency": "CNY", "models": {k: v for k, v in USAGE_JSON["models"].items()
                                                       if k != "deepseek-v4-pro"}}
        r2 = calc.compute(usage_no_pro, self.pricing, "CNY", only=["pro"])
        self.assertIn("deepseek-v4-pro", r2["models"])
        self.assertEqual(r2["models"]["deepseek-v4-pro"]["tokens"]["output"], 0)
        self.assertEqual(sum(r2["totals"]["old"].values()), 0.0)
        self.assertIn("deepseek-v4-pro", r2["missing_models"])

    def test_export_doc_full_report(self):
        doc = calc.parse_export_csvs(AMOUNT_DAILY, COST_CSV)
        r = calc.compute(doc, self.pricing, "CNY")
        # pro 旧价 = 12M*0.025 + 300k*3 + 100k*6 元/M
        pro = r["models"]["deepseek-v4-pro"]
        self.assertAlmostEqual(sum(pro["old_cost"].values()),
                               12_000_000 / 1e6 * 0.025 + 300_000 / 1e6 * 3.0 + 100_000 / 1e6 * 6.0)
        self.assertAlmostEqual(pro["actual_cost"], 1.5)
        self.assertIn("deepseek-v4-pro", r["models"])
        self.assertIn("deepseek-v4-flash", r["models"])

    def test_sample_usage_per_model(self):
        sample = calc.load_usage_input(ROOT / "sample_usage.json")
        r = calc.compute(sample, self.pricing, "CNY")
        # deepseek-chat 别名并入 flash：350M+5M 命中、120M+1M 未命中、55M+0.5M 输出
        flash = r["models"]["deepseek-v4-flash"]
        self.assertEqual(flash["tokens"]["input_cache_hit"], 355_000_000)
        self.assertEqual(flash["tokens"]["input_cache_miss"], 121_000_000)
        self.assertEqual(flash["tokens"]["output"], 55_500_000)
        self.assertAlmostEqual(flash["actual_cost"], 237.0)
        # pro 旧价 = 5M*0.025 + 2M*3 + 0.8M*6 元/M = 10.925，与 actual_cost 一致
        pro = r["models"]["deepseek-v4-pro"]
        self.assertAlmostEqual(sum(pro["old_cost"].values()), 10.925, places=3)
        self.assertAlmostEqual(pro["actual_cost"], 10.925, places=3)


if __name__ == "__main__":
    unittest.main()
