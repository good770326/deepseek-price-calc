#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DeepSeek API 价格计算器 —— 调价前后对比

价格基准（官方文档）:
  * 调整前（现行）: 固定单价，北京时间 2026-08-17 00:00 前
  * 新价格: 峰谷计价，北京时间 2026-08-17 00:00 起（高峰 09:00-12:00 / 14:00-18:00，
    每天 7 小时；低谷价 = 高峰价的一半）。

输入（--usage，可多个，自动合并）:
  * usage JSON（usage.template.json 手动填写，或 fetch_usage.py 的输出）
  * 平台「用量」页导出的 usage_data_*.zip（内含 amount-*.csv 与 cost-*.csv）
  * 从导出 zip 解压出的 amount-*.csv / cost-*.csv
  * 目录：自动扫描其中的全部导出 zip（无 zip 时扫描 CSV）

计算模式:
  * 默认合并计算（flash + pro 等全部有价格的模型一起算）
  * --model 只算指定模型（可多次指定，支持别名 flash / pro / v4-flash / deepseek-chat …）
  * --split 逐模型分别计算（每个模型一份报告），最后再输出合并计算

用法:
  python calc.py --usage usage.json
  python calc.py --usage usage.json --model deepseek-v4-flash
  python calc.py --usage usage.json --model flash --model pro
  python calc.py --usage usage.json --split
  python calc.py --usage D:/SUNDRY/deepseek-usage
  python calc.py --usage usage_data_2026-06-01_2026-06-30.zip usage_data_2026-07-01_2026-07-31.zip
  python calc.py --usage usage.json --json
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import zipfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
DEFAULT_PRICING = HERE / "pricing.json"

# 北京时间高峰小时（0-23）
PEAK_HOURS = {9, 10, 11, 14, 15, 16, 17}

COMPONENTS = ("input_cache_hit", "input_cache_miss", "output")
COMPONENT_LABELS = {
    "input_cache_hit": "输入·缓存命中",
    "input_cache_miss": "输入·缓存未命中",
    "output": "输出",
}
SCENARIO_LABELS = {
    "off_peak": "低谷",
    "peak": "高峰",
    "exact": "按时段精确",
}

# 平台导出 amount CSV 的 type -> 内部字段名（request_count 仅作参考，不参与计费）
EXPORT_TYPE_MAP = {
    "input_cache_hit_tokens": "input_cache_hit",
    "input_cache_miss_tokens": "input_cache_miss",
    "output_tokens": "output",
}

CLI_EXAMPLES = """\
示例:
  # 合并计算（默认：全部有价格的模型一起算）
  python calc.py --usage usage.json

  # 分开计算：只算某一个模型（别名 flash/pro/v4-flash/deepseek-chat 等均可）
  python calc.py --usage usage.json --model deepseek-v4-flash
  python calc.py --usage usage.json --model pro

  # 逐模型分别计算，最后再合并
  python calc.py --usage usage.json --split

  # 直接读平台「用量」页导出的文件（zip / CSV / 目录；多个输入自动合并）
  python calc.py --usage D:/SUNDRY/deepseek-usage
  python calc.py --usage usage_data_2026-06-01_2026-06-30.zip usage_data_2026-07-01_2026-07-31.zip

  # 输出 JSON，便于脚本处理
  python calc.py --usage usage.json --json
"""


def load_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def load_pricing(path: Path = DEFAULT_PRICING) -> dict:
    return load_json(path)


def normalize_model(name: str, aliases: dict) -> str:
    key = name.strip().lower().replace("_", "-")
    return aliases.get(key, name.strip())


# ---------------------------------------------------------------------------
# 用量数据读取：usage JSON / 平台导出 zip / CSV / 目录
# ---------------------------------------------------------------------------

def parse_usage_models(usage: dict, aliases: dict) -> dict:
    """合并同名模型，返回 {canonical: {components, hourly?, actual_cost?}}。"""
    merged: dict = {}
    raw_models = usage.get("models") or usage.get("usage") or {}
    for raw_name, data in (raw_models or {}).items():
        canonical = normalize_model(raw_name, aliases)
        slot = merged.setdefault(canonical, {})
        for c in COMPONENTS:
            slot[c] = slot.get(c, 0) + int(float(data.get(c, 0) or 0))
        if data.get("hourly"):
            slot.setdefault("hourly", {})
            for hour, hdata in data["hourly"].items():
                hslot = slot["hourly"].setdefault(str(int(hour)), {})
                for c in COMPONENTS:
                    hslot[c] = hslot.get(c, 0) + int(float(hdata.get(c, 0) or 0))
        if data.get("actual_cost") is not None:
            slot["actual_cost"] = slot.get("actual_cost", 0) + float(data.get("actual_cost", 0) or 0)
    return merged


def _flatten_daily_months(daily: dict) -> dict:
    """fetch_usage.py 输出的 daily 是 {月份: {日期: {...}}}，展开为 {日期: {...}}。"""
    if not daily:
        return {}
    keys = list(daily)
    if all(isinstance(k, str) and len(k) == 7 and k[4] == "-" for k in keys):
        out: dict = {}
        for month, days in daily.items():
            if isinstance(days, dict):
                out.update(days)
        return out
    return daily


def merge_usage_docs(docs: list, source: str | None = None) -> dict:
    """合并多个 usage 文档：models（含 hourly）与 daily 逐项相加，actual_cost 累加。"""
    out = {"currency": None, "source": source, "files": [], "models": {}, "daily": {}}
    for doc in docs:
        if not doc:
            continue
        cur = (doc.get("currency") or "").upper()
        if cur in ("CNY", "USD") and not out["currency"]:
            out["currency"] = cur
        src_files = [str(f) for f in (doc.get("files") or [])]
        if src_files:
            out["files"].extend(src_files)
        elif doc.get("source"):
            out["files"].append(str(doc["source"]))
        for model, data in (doc.get("models") or {}).items():
            slot = out["models"].setdefault(model, {})
            for c in COMPONENTS:
                slot[c] = slot.get(c, 0) + int(float(data.get(c, 0) or 0))
            if data.get("actual_cost") is not None:
                slot["actual_cost"] = round(
                    slot.get("actual_cost", 0.0) + float(data.get("actual_cost", 0) or 0), 6)
            if data.get("hourly"):
                hout = slot.setdefault("hourly", {})
                for hour, hdata in data["hourly"].items():
                    hslot = hout.setdefault(str(int(hour)), {})
                    for c in COMPONENTS:
                        hslot[c] = hslot.get(c, 0) + int(float(hdata.get(c, 0) or 0))
        for date, per_model in _flatten_daily_months(doc.get("daily") or {}).items():
            dslot = out["daily"].setdefault(date, {})
            for model, v in per_model.items():
                mslot = dslot.setdefault(model, {})
                for c in COMPONENTS:
                    mslot[c] = mslot.get(c, 0) + int(float(v.get(c, 0) or 0))
                if v.get("cost") is not None:
                    mslot["cost"] = round(mslot.get("cost", 0.0) + float(v.get("cost", 0) or 0), 6)
    out["currency"] = out["currency"] or "CNY"
    return out


def parse_export_csvs(amount_text: str, cost_text: str, source: str = "") -> dict:
    """解析平台「用量」页导出的 amount / cost CSV 文本，返回 usage 文档。

    自动识别时段粒度：所有行都对齐 00:00（日级导出）时不生成 hourly；
    存在小时级行（例如当天的 24h 窗口导出）时为各模型附带 hourly 明细，
    新价格的「按时段精确」场景即可启用。"""
    models: dict = {}
    daily: dict = {}
    hourly: dict = {}  # model -> {hour: {component: tokens}}
    currency = "CNY"
    intraday = False

    for row in csv.DictReader(io.StringIO(amount_text)):
        start_iso = (row.get("start_time_iso") or "").strip()
        if not start_iso:
            continue
        key = EXPORT_TYPE_MAP.get((row.get("type") or "").strip())
        if key is None:
            continue
        model = (row.get("model") or "unknown").strip()
        try:
            amount = int(round(float(row.get("amount", 0) or 0)))
        except ValueError:
            amount = 0
        slot = models.setdefault(model, {"input_cache_hit": 0, "input_cache_miss": 0, "output": 0})
        slot[key] = slot.get(key, 0) + amount
        dslot = daily.setdefault(start_iso[:10], {}).setdefault(model, {
            "input_cache_hit": 0, "input_cache_miss": 0, "output": 0, "cost": 0.0})
        dslot[key] = dslot.get(key, 0) + amount
        if start_iso[11:16] != "00:00":
            intraday = True
        hh = start_iso[11:13]
        if hh.isdigit() and 0 <= int(hh) <= 23:
            hslot = hourly.setdefault(model, {}).setdefault(str(int(hh)),
                                                            {"input_cache_hit": 0, "input_cache_miss": 0, "output": 0})
            hslot[key] = hslot.get(key, 0) + amount

    for row in csv.DictReader(io.StringIO(cost_text)):
        start_iso = (row.get("start_time_iso") or "").strip()
        model = (row.get("model") or "unknown").strip()
        if not start_iso or not model:
            continue
        try:
            cost = float(row.get("cost", 0) or 0)
        except ValueError:
            cost = 0.0
        cur = (row.get("currency") or "").strip().upper()
        if cur in ("CNY", "USD"):
            currency = cur
        mslot = models.setdefault(model, {"input_cache_hit": 0, "input_cache_miss": 0, "output": 0})
        mslot["actual_cost"] = round(mslot.get("actual_cost", 0.0) + cost, 6)
        dslot = daily.setdefault(start_iso[:10], {}).setdefault(model, {
            "input_cache_hit": 0, "input_cache_miss": 0, "output": 0, "cost": 0.0})
        dslot["cost"] = round(dslot.get("cost", 0.0) + cost, 6)

    if intraday:
        for model, h in hourly.items():
            if model in models:
                models[model]["hourly"] = h

    return {"currency": currency, "models": models, "daily": daily,
            "source": source or "平台导出 CSV（amount / cost）"}


def parse_export_zip(data: bytes, source: str = "") -> dict:
    """解析平台导出的 usage_data_*.zip（内含 amount-*.csv 与 cost-*.csv）。"""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError(f"不是有效的 zip 文件: {e}")
    docs = []
    with zf:
        for name in zf.namelist():
            base = name.rsplit("/", 1)[-1]
            text = zf.read(name).decode("utf-8-sig", "replace")
            label = f"{source}:{name}" if source else name
            if "amount" in base:
                docs.append(parse_export_csvs(text, "", source=label))
            elif "cost" in base:
                docs.append(parse_export_csvs("", text, source=label))
    if not docs:
        raise ValueError("zip 中没有 amount-*.csv / cost-*.csv 文件")
    merged = merge_usage_docs(docs, source=source or "平台导出 zip")
    merged["files"] = [source] if source else []
    return merged


def load_usage_input(path: Path) -> dict:
    """读取用量数据：usage JSON / 平台导出 zip / CSV / 目录（自动扫描其中全部导出文件）。"""
    if path.is_dir():
        zips = sorted(path.rglob("*.zip"))
        docs = []
        if zips:
            for z in zips:
                docs.append(parse_export_zip(z.read_bytes(), source=str(z)))
        else:
            amount_texts, cost_texts = [], []
            for f in sorted(path.rglob("*.csv")):
                if "amount" in f.name:
                    amount_texts.append((str(f), f.read_text(encoding="utf-8-sig", errors="replace")))
                elif "cost" in f.name:
                    cost_texts.append((str(f), f.read_text(encoding="utf-8-sig", errors="replace")))
            for fname, t in amount_texts:
                docs.append(parse_export_csvs(t, "", source=fname))
            for fname, t in cost_texts:
                docs.append(parse_export_csvs("", t, source=fname))
        if not docs:
            raise SystemExit(f"目录中没有找到导出的用量文件（*.zip 或 amount/cost CSV）: {path}")
        return merge_usage_docs(docs, source=f"目录: {path}")

    data = path.read_bytes()
    name = path.name
    if name.lower().endswith(".zip") or data[:2] == b"PK":
        return parse_export_zip(data, source=str(path))
    if name.lower().endswith(".csv"):
        text = data.decode("utf-8-sig", "replace")
        # amount CSV 含 type 列；cost CSV 含 wallet_type 列
        if "amount" in name or "type" in text[:400]:
            return parse_export_csvs(text, "", source=str(path))
        return parse_export_csvs("", text, source=str(path))
    try:
        return load_json(path)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise SystemExit(f"无法识别的用量文件格式（支持 usage JSON / 导出 zip / CSV / 目录）: {path}\n{e}")


# ---------------------------------------------------------------------------
# 计费计算
# ---------------------------------------------------------------------------

def component_costs(price_map: dict, tokens: dict) -> dict:
    """price_map: {component: 元/百万tokens}; tokens: {component: token数} -> {component: 费用}"""
    return {c: (tokens.get(c, 0) or 0) / 1_000_000.0 * float(price_map.get(c, 0) or 0) for c in COMPONENTS}


def new_scenarios(prices_new: dict, tokens: dict) -> dict:
    """返回 {scenario: {component: 费用}}（含 exact 若有按时段数据）"""
    off = prices_new["off_peak"]
    peak = prices_new["peak"]
    out = {
        "off_peak": component_costs(off, tokens),
        "peak": component_costs(peak, tokens),
    }
    hourly = tokens.get("hourly")
    if hourly:
        exact = {c: 0.0 for c in COMPONENTS}
        for hour, hdata in hourly.items():
            pmap = peak if int(hour) in PEAK_HOURS else off
            for c, v in component_costs(pmap, hdata).items():
                exact[c] += v
        out["exact"] = exact
    return out


def fmt_int(n: float) -> str:
    return f"{int(round(n)):,}"


def fmt_money(v: float, currency: str) -> str:
    return f"{v:,.4f}" if currency == "USD" else f"{v:,.2f}"


def fmt_mult(v: float) -> str:
    return f"{v:,.2f}×"


def compute(usage: dict, pricing: dict, currency: str, only: list | None = None) -> dict:
    """计算原价 vs 新价。only: 模型名列表（支持别名），只计算这些模型；None 为全部。"""
    currency = currency.upper()
    if currency not in pricing["currencies"]:
        currency = "CNY"
    cur = pricing["currencies"][currency]
    old_prices, new_prices = cur["old"], cur["new"]
    aliases = pricing.get("aliases", {})

    merged = parse_usage_models(usage, aliases)

    requested, missing = None, []
    if only:
        requested = [normalize_model(m, aliases) for m in only]
        present = set(merged)
        for w in requested:
            if w not in present:
                missing.append(w)
        # 有价格的缺失模型以 0 用量计入（报告里可见）；无价格的缺失模型只记入 missing 提示
        merged = {w: merged.get(w, {}) for w in dict.fromkeys(requested)
                  if w in present or w in old_prices}

    result = {
        "currency": currency,
        "symbol": cur["symbol"],
        "unit": cur["unit"],
        "source": usage.get("source"),
        "files": usage.get("files") or ([usage["source"]] if usage.get("source") else []),
        "requested_models": requested,
        "missing_models": missing,
        "models": {},
        "unpriced_models": [],
        "totals": {
            "tokens": {c: 0 for c in COMPONENTS},
            "old": {c: 0.0 for c in COMPONENTS},
            "new": {s: {c: 0.0 for c in COMPONENTS} for s in SCENARIO_LABELS},
            "actual_cost": None,
        },
    }

    for model, tokens in merged.items():
        if model not in old_prices:
            result["unpriced_models"].append(
                {"model": model, "tokens": {c: tokens.get(c, 0) for c in COMPONENTS}}
            )
            continue
        old_costs = component_costs(old_prices[model], tokens)
        new_costs = new_scenarios(new_prices[model], tokens)
        result["models"][model] = {
            "tokens": {c: tokens.get(c, 0) for c in COMPONENTS},
            "old_cost": old_costs,
            "new_cost": new_costs,
            "actual_cost": tokens.get("actual_cost"),
        }
        for c in COMPONENTS:
            result["totals"]["tokens"][c] += result["models"][model]["tokens"][c]
            result["totals"]["old"][c] += old_costs[c]
            for s in SCENARIO_LABELS:
                if s in new_costs:
                    result["totals"]["new"][s][c] += new_costs[s][c]
        if tokens.get("actual_cost") is not None:
            result["totals"]["actual_cost"] = (result["totals"]["actual_cost"] or 0.0) + tokens["actual_cost"]

    return result


def print_report(result: dict, pricing: dict, title: str | None = None, show_prices: bool = True) -> None:
    sym = result["symbol"]
    cur = result["currency"]
    cur_data = pricing["currencies"][cur]
    meta = pricing["meta"]

    if title:
        print()
        print("─" * 86)
        print(f"◆ {title}")

    print("=" * 86)
    print("DeepSeek API 价格计算器 —— 调价前后对比（数据来源：官方定价页）")
    print(f"  官方定价页: {meta['source_zh']}")
    print(f"  抓取日期: {meta['fetched_at']}")
    if result.get("files"):
        shown = [f for f in result["files"] if f][:3]
        print(f"  用量来源: {', '.join(shown)}" + (" …" if len(result["files"]) > 3 else ""))
    print("=" * 86)

    if show_prices:
        print()
        print("【一、价格表】（单位:", cur_data["unit"], "）")
        print(f"  调整前: {meta['old_note']}")
        print(f"  新价格: {meta['new_note']}")
        print(f"  高峰时段: {meta['peak_hours_note']}")
        print()
        header = (f"  {'模型':<18}{'项目':<14}{'旧价':>12}{'新价·低谷':>12}"
                  f"{'新价·高峰':>12}{'低谷倍数':>11}{'高峰倍数':>11}")
        print(header)
        print("  " + "-" * (len(header) - 2))
        for model in cur_data["old"]:
            op = cur_data["old"][model]
            np_ = cur_data["new"][model]
            for i, c in enumerate(COMPONENTS):
                off, pk = np_["off_peak"][c], np_["peak"][c]
                mult_off = off / op[c] if op[c] else float("inf")
                mult_pk = pk / op[c] if op[c] else float("inf")
                model_cell = model if i == 0 else ""
                print(
                    f"  {model_cell:<18}{COMPONENT_LABELS[c]:<14}{op[c]:>12.4f}{off:>12.4f}{pk:>12.4f}"
                    f"{mult_off:>10.2f}×{mult_pk:>10.2f}×"
                )
            print()

    filter_note = ""
    if result.get("requested_models"):
        filter_note = f"（模型筛选: {', '.join(result['requested_models'])}）"
    print(f"【二、用量与费用估算】{filter_note}")
    for model, e in result["models"].items():
        t = e["tokens"]
        print(f"  ▎模型: {model}")
        print(f"    用量: 缓存命中 {fmt_int(t['input_cache_hit'])} | 缓存未命中 "
              f"{fmt_int(t['input_cache_miss'])} | 输出 {fmt_int(t['output'])} tokens")
        print(f"      {'项目':<14}{'旧价':>12}" + "".join(f"{SCENARIO_LABELS[s]:>12}" for s in ("off_peak", "peak")))
        for c in COMPONENTS:
            print(
                f"      {COMPONENT_LABELS[c]:<14}"
                f"{fmt_money(e['old_cost'][c], cur):>12}"
                f"{fmt_money(e['new_cost']['off_peak'][c], cur):>12}"
                f"{fmt_money(e['new_cost']['peak'][c], cur):>12}"
            )
        base = sum(e["old_cost"].values())
        low = sum(e["new_cost"]["off_peak"].values())
        high = sum(e["new_cost"]["peak"].values())
        print(f"      {'小计':<14}{fmt_money(base, cur):>12}"
              f"{fmt_money(low, cur):>12}{fmt_money(high, cur):>12}")
        if base > 0:
            print(f"      涨价倍数: 低谷 {fmt_mult(low / base)} ~ 高峰 {fmt_mult(high / base)}")
        if "exact" in e["new_cost"]:
            ex = sum(e["new_cost"]["exact"].values())
            print(f"      按时段精确: {sym}{fmt_money(ex, cur)}"
                  f"{('（倍数 ' + fmt_mult(ex / base) + '）') if base else ''}")
        if e.get("actual_cost") is not None:
            ac = e["actual_cost"]
            print(f"      平台实际扣费: {sym}{fmt_money(ac, cur)}"
                  f"（旧价计算 {sym}{fmt_money(base, cur)}"
                  f"{('，倍数 ' + fmt_mult(ac / base) + '）') if base else '）'}")
        print()

    t = result["totals"]
    if result["models"]:
        print("【三、总计】")
        print(f"  总用量: 缓存命中 {fmt_int(t['tokens']['input_cache_hit'])} | 缓存未命中 "
              f"{fmt_int(t['tokens']['input_cache_miss'])} | 输出 {fmt_int(t['tokens']['output'])} tokens")
        old = sum(t["old"].values())
        low = sum(t["new"]["off_peak"].values())
        high = sum(t["new"]["peak"].values())
        print(f"  旧价合计: {sym}{fmt_money(old, cur)}")
        print(f"  新价合计: 全低谷 {sym}{fmt_money(low, cur)} / 全高峰 {sym}{fmt_money(high, cur)}")
        has_exact = any("exact" in m["new_cost"] for m in result["models"].values())
        exact_total = sum(t["new"]["exact"].values())
        if has_exact:
            print(f"  新价合计·按时段精确: {sym}{fmt_money(exact_total, cur)}")
        if old > 0:
            print(f"  涨价倍数: 低谷 {fmt_mult(low / old)} ~ 高峰 {fmt_mult(high / old)}")
            print(f"  新增费用: 全低谷 {sym}{fmt_money(low - old, cur)} / 全高峰 {sym}{fmt_money(high - old, cur)}"
                  f"{(' / 按时段精确 ' + sym + fmt_money(exact_total - old, cur)) if has_exact else ''}")
        if t["actual_cost"] is not None:
            print(f"  平台实际扣费合计: {sym}{fmt_money(t['actual_cost'], cur)}（用于校验旧价计算）")
    else:
        print("【三、总计】没有可计价的模型数据。")

    if result.get("missing_models"):
        print()
        print("【注意】以下模型在用量数据中没有记录（已按 0 用量计入）:")
        for m in result["missing_models"]:
            print(f"  - {m}")

    if result["unpriced_models"]:
        print()
        print("【注意】以下模型在官方定价页中没有对应价格，已从费用计算中排除:")
        for u in result["unpriced_models"]:
            print(f"  - {u['model']}: {u['tokens']}")

    print()


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="calc.py",
        description="DeepSeek 调价前后价格计算器（支持平台导出文件、模型筛选与分开/合并计算）",
        epilog=CLI_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--usage", nargs="+", required=True, metavar="PATH",
                    help="用量数据：usage JSON / 平台导出 zip / CSV / 目录；多个输入自动合并")
    ap.add_argument("--pricing", default=str(DEFAULT_PRICING), help="价格 JSON 文件路径")
    ap.add_argument("--currency", default=None, choices=["CNY", "USD"],
                    help="计价货币（默认取用量文件里的 currency 字段，缺省 CNY）")
    ap.add_argument("--model", action="append", default=[], metavar="NAME",
                    help="只计算指定模型，可多次指定（别名 flash/pro/v4-flash/deepseek-chat 等）")
    ap.add_argument("--split", action="store_true",
                    help="逐模型分别计算（每个模型一份报告），最后输出合并计算")
    ap.add_argument("--json", action="store_true", help="输出 JSON（便于脚本处理）")
    args = ap.parse_args()

    docs = [load_usage_input(Path(p)) for p in args.usage]
    usage = merge_usage_docs(docs, source=", ".join(args.usage))
    pricing = load_pricing(Path(args.pricing))
    currency = (args.currency or usage.get("currency") or "CNY").upper()

    if args.split:
        cur = pricing["currencies"].get(currency) or pricing["currencies"]["CNY"]
        aliases = pricing.get("aliases", {})
        merged = parse_usage_models(usage, aliases)
        if args.model:
            wanted = [normalize_model(m, aliases) for m in args.model]
        else:
            wanted = [m for m in cur["old"] if m in merged]
        results, combined = [], None
        for m in wanted:
            r = compute(usage, pricing, currency, only=[m])
            results.append(r)
            if not args.json:
                print_report(r, pricing, title=f"单独计算 · {m}", show_prices=(m == wanted[0]))
        combined = compute(usage, pricing, currency, only=args.model or None)
        if not args.json:
            print_report(combined, pricing,
                         title=f"合并计算{(' · ' + ', '.join(args.model)) if args.model else ' · 全部模型'}",
                         show_prices=not wanted)
        if args.json:
            print(json.dumps({"split": results, "combined": combined}, ensure_ascii=False, indent=2))
        return 0

    result = compute(usage, pricing, currency, only=args.model or None)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_report(result, pricing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
