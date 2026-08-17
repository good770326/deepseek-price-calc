#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成独立网页 calculator.html：嵌入官方价格表与逐日用量明细（日期 → 模型 → 缓存命中/未命中/输出/实际扣费）。
页面内可选日期范围与模型筛选（全部 / 单个模型），实时计算范围内总计与每日明细（原价 / 新低谷价 / 新高峰价 / 涨幅 / 命中率）。

用法:
  python build_web.py                                    # 用 fetched_daily.json（fetch_usage.py --daily-out 的输出）
  python build_web.py --usage D:/SUNDRY/deepseek-usage   # 直接读平台「用量」页导出的 zip / CSV / 目录
  python build_web.py --usage usage_combined.json        # 用 usage JSON（含 daily 字段）
  python build_web.py --usage usage_a.zip usage_b.zip    # 多个输入自动合并
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import calc as calcmod  # noqa: E402

SHORT = {"input_cache_hit": "hit", "input_cache_miss": "miss", "output": "output"}
DAILY_SOURCE = "fetched_daily.json"


def flatten_day_dict(per_date_models: dict, aliases: dict | None = None) -> dict:
    """{日期: {模型: {input_cache_hit, input_cache_miss, output, cost}}}
    -> {日期: {模型: {hit, miss, output, cost}}}（过滤未来日期；模型名按别名归一化并合并）"""
    today = datetime.date.today().isoformat()
    out: dict = {}
    for date, models in per_date_models.items():
        if date > today:
            continue
        slot = out.setdefault(date, {})
        for model, v in models.items():
            name = calcmod.normalize_model(model, aliases) if aliases else model
            d = slot.setdefault(name, {"hit": 0, "miss": 0, "output": 0, "cost": 0.0})
            d["hit"] += int(v.get("input_cache_hit", 0) or 0)
            d["miss"] += int(v.get("input_cache_miss", 0) or 0)
            d["output"] += int(v.get("output", 0) or 0)
            d["cost"] = round(d["cost"] + float(v.get("cost", 0) or 0), 6)
    return out


def flatten_daily(aliases: dict | None = None) -> dict:
    """fetched_daily.json: {月份: {日期: {模型: {...}}}} -> 平铺 {日期: {...}}"""
    src = HERE / DAILY_SOURCE
    if not src.exists():
        return {}
    raw = calcmod.load_json(src)
    flat: dict = {}
    for month, days in raw.items():
        flat.update(flatten_day_dict(days, aliases))
    return flat


def main() -> int:
    ap = argparse.ArgumentParser(description="生成独立网页 calculator.html（嵌入价格表与逐日用量）")
    ap.add_argument("--usage", nargs="*", default=None, metavar="PATH",
                    help="用量数据：usage JSON / 平台导出 zip / CSV / 目录（缺省读 fetched_daily.json）")
    ap.add_argument("--out", default="calculator.html", help="输出 HTML 路径（缺省 calculator.html）")
    args = ap.parse_args()

    pricing = calcmod.load_pricing()
    aliases = pricing.get("aliases", {})

    # 仅人民币计价（页面不展示 USD）
    cur = pricing["currencies"]["CNY"]
    prices: dict = {}
    for model in cur["old"]:
        prices[model] = {
            SHORT[c]: {
                "old": cur["old"][model][c],
                "off": cur["new"][model]["off_peak"][c],
                "peak": cur["new"][model]["peak"][c],
            }
            for c in calcmod.COMPONENTS
        }

    if args.usage:
        docs = [calcmod.load_usage_input(Path(p)) for p in args.usage]
        merged = calcmod.merge_usage_docs(docs, source=", ".join(args.usage))
        daily = flatten_day_dict(merged["daily"], aliases)
        daily_source = ", ".join(args.usage)
    else:
        daily = flatten_daily(aliases)
        daily_source = DAILY_SOURCE

    payload = {
        "meta": pricing["meta"],
        "peak_hours": sorted(calcmod.PEAK_HOURS),
        "prices": prices,
        "daily": daily,
        "daily_source": daily_source,
        "built_at": time.strftime("%Y-%m-%d %H:%M"),
    }

    template = (HERE / "web" / "template.html").read_text(encoding="utf-8")
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = template.replace("__APP_DATA__", data_json)
    out = HERE / args.out
    out.write_text(html, encoding="utf-8")
    dates = sorted(daily)
    print(f"已生成 {out}（{len(html)/1024:.0f} KB）")
    print(f"  逐日数据: {len(dates)} 天（{dates[0] if dates else '-'} ~ {dates[-1] if dates else '-'}），"
          f"来源: {daily_source}")
    if not dates:
        print("  [警告] 没有逐日数据，页面将没有折线；请确认用量数据来源是否正确。")
    print("  用浏览器打开该文件即可查看，无需启动服务器。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
