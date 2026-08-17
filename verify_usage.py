#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DeepSeek 用量校验 —— 平台实际扣费 vs 价格表重算

把「平台实际扣费」与「tokens × 官方价格表重算的费用」逐日对比；数据里带小时级明细时
再逐小时按时段单价核对。

校验口径:
  * 调价日（pricing.json 的 effective_date_beijing，北京时间 00:00）之前:
    平台按旧价（固定单价）计费 → 实际扣费应与旧价重算**精确一致**；
  * 调价日起: 平台按新价峰谷计费 → 实际扣费应落在 [全低谷, 全高峰] **区间内**；
  * 小时级数据（当天 24h 窗口）: 逐小时按时段单价（9-12/14-18 点高峰，其余低谷）核对，
    应与实际扣费**精确一致**。

数据粒度说明: 平台页面手动导出的 zip 只有日级，只能做逐日核对（调价日后只能确认
「落在区间内」）；小时级明细只有导出接口的 ≤24h 窗口才有——用 --live 实时抓取当天
（或 --date 指定某天）做逐小时核对。

用法:
  # 校验已有数据（手动导出的 zip / CSV / 目录 / usage JSON，多个输入自动合并）
  python verify_usage.py --usage D:/SUNDRY/deepseek-usage

  # 实时抓取当天 24h 窗口，逐小时校验（令牌获取方式同 fetch_usage.py）
  python verify_usage.py --live --secrets secrets.json
  python verify_usage.py --live --session-token xxxx --date 2026-08-17

  # 日级数据 + 当天小时级一起校验
  python verify_usage.py --usage D:/SUNDRY/deepseek-usage --live --secrets secrets.json

退出码: 0 = 全部通过；1 = 存在不一致（可用于脚本/CI）。
"""
from __future__ import annotations

import argparse
import csv
import datetime
import io
import json
import os
import sys
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import calc as calcmod  # noqa: E402
import fetch_usage as fetchmod  # noqa: E402

EPS = 0.0005  # 0.05 分以内的差异视为一致（应对平台四舍五入）
DEFAULT_BOUNDARY = "2026-08-17"


# ---------------------------------------------------------------------------
# 纯计算（可单测）
# ---------------------------------------------------------------------------

def boundary_date(pricing: dict) -> str:
    """调价生效日（北京时间，YYYY-MM-DD）。"""
    return (pricing.get("meta") or {}).get("effective_date_beijing") or DEFAULT_BOUNDARY


def day_estimates(cur: dict, model: str, tokens: dict) -> tuple:
    """返回 (旧价重算, 新价·全低谷, 新价·全高峰)。tokens: {input_cache_hit, ...}"""
    op = cur["old"][model]
    np_ = cur["new"][model]
    old = sum((tokens.get(c, 0) or 0) / 1e6 * op[c] for c in calcmod.COMPONENTS)
    lo = sum((tokens.get(c, 0) or 0) / 1e6 * np_["off_peak"][c] for c in calcmod.COMPONENTS)
    hi = sum((tokens.get(c, 0) or 0) / 1e6 * np_["peak"][c] for c in calcmod.COMPONENTS)
    return old, lo, hi


def check_day(date: str, model: str, tokens: dict, cost, cur: dict, boundary: str) -> dict:
    """核对某天某模型。返回 {status: ok|ok_band|fail|skip, ...}。"""
    old, lo, hi = day_estimates(cur, model, tokens)
    r = {"date": date, "model": model, "cost": cost, "old": old, "lo": lo, "hi": hi}
    if cost is None:
        r["status"] = "skip"
        return r
    if date < boundary:
        r["diff"] = cost - old
        r["status"] = "ok" if abs(r["diff"]) <= EPS else "fail"
        return r
    if lo - EPS <= cost <= hi + EPS:
        r["status"] = "ok_band"
        return r
    r["status"] = "fail"
    return r


def check_hour(date: str, hour: int, model: str, tokens: dict, cost: float, cur: dict) -> dict:
    """核对某小时。返回 {status: ok|fail, est, diff, period, ...}。"""
    np_ = cur["new"][model]
    pmap = np_["peak"] if hour in calcmod.PEAK_HOURS else np_["off_peak"]
    est = sum((tokens.get(c, 0) or 0) / 1e6 * pmap[c] for c in calcmod.COMPONENTS)
    diff = cost - est
    return {
        "date": date, "hour": hour, "model": model, "cost": cost, "est": est, "diff": diff,
        "period": "高峰" if hour in calcmod.PEAK_HOURS else "低谷",
        "status": "ok" if abs(diff) <= EPS else "fail",
    }


def collect_hour_rows(amount_text: str, cost_text: str) -> tuple:
    """从导出 CSV 文本提取小时级行（00:00 对齐的日级行忽略）。
    返回 (hour_tokens, hour_costs)：
      hour_tokens[(date, hour, model)] = {input_cache_hit, ...}
      hour_costs[(date, hour, model)] = 扣费"""
    hour_tokens: dict = {}
    hour_costs: dict = {}
    for row in csv.DictReader(io.StringIO(amount_text)):
        s = (row.get("start_time_iso") or "").strip()
        if not s or s[11:16] == "00:00":
            continue
        key = calcmod.EXPORT_TYPE_MAP.get((row.get("type") or "").strip())
        if not key:
            continue
        k = (s[:10], int(s[11:13]), (row.get("model") or "unknown").strip())
        slot = hour_tokens.setdefault(k, {c: 0 for c in calcmod.COMPONENTS})
        try:
            slot[key] += int(round(float(row.get("amount", 0) or 0)))
        except ValueError:
            pass
    for row in csv.DictReader(io.StringIO(cost_text)):
        s = (row.get("start_time_iso") or "").strip()
        if not s or s[11:16] == "00:00":
            continue
        try:
            cost = float(row.get("cost", 0) or 0)
        except ValueError:
            continue
        k = (s[:10], int(s[11:13]), (row.get("model") or "unknown").strip())
        hour_costs[k] = hour_costs.get(k, 0.0) + cost
    return hour_tokens, hour_costs


def merge_hour_maps(a: dict, b: dict, is_cost: bool = False) -> None:
    for k, v in b.items():
        if is_cost:
            a[k] = round(a.get(k, 0.0) + v, 6)
        else:
            slot = a.setdefault(k, {c: 0 for c in calcmod.COMPONENTS})
            for c in calcmod.COMPONENTS:
                slot[c] += v.get(c, 0)


# ---------------------------------------------------------------------------
# 输入读取
# ---------------------------------------------------------------------------

def _texts_from(path: Path):
    """yield (kind, text)，kind ∈ {amount, cost}。目录递归；zip 按条目名；CSV 按文件名。"""
    if path.is_dir():
        files = sorted(path.rglob("*.zip")) or sorted(path.rglob("*.csv"))
        for f in files:
            yield from _texts_from(f)
        return
    if path.name.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as zf:
            for n in zf.namelist():
                base = n.rsplit("/", 1)[-1]
                if "amount" in base:
                    yield ("amount", zf.read(n).decode("utf-8-sig", "replace"))
                elif "cost" in base:
                    yield ("cost", zf.read(n).decode("utf-8-sig", "replace"))
        return
    if path.name.lower().endswith(".csv"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        kind = "amount" if ("amount" in path.name or "type" in text[:400]) else "cost"
        yield (kind, text)


def collect_hourly(paths: list) -> tuple:
    """从 --usage 的原始导出文件中收集小时级行（usage JSON 无小时级，自动跳过）。"""
    hour_tokens: dict = {}
    hour_costs: dict = {}
    for p in paths:
        for kind, text in _texts_from(p):
            ht, hc = collect_hour_rows(text, "") if kind == "amount" else ({}, {})
            if kind == "cost":
                ht, hc = {}, collect_hour_rows("", text)[1]
            merge_hour_maps(hour_tokens, ht)
            merge_hour_maps(hour_costs, hc, is_cost=True)
    return hour_tokens, hour_costs


def fetch_live_day(token: str, date: datetime.date) -> tuple:
    """调用导出接口抓某天 24h 窗口（小时级），返回 (usage_doc, hour_tokens, hour_costs)。"""
    start = datetime.datetime(date.year, date.month, date.day)
    end = start + datetime.timedelta(days=1)
    url = (f"{fetchmod.PLATFORM_BASE}/api/v0/usage/export?"
           + urllib.parse.urlencode({"start": fetchmod.to_ts(start), "end": fetchmod.to_ts(end),
                                     "tz": 8 * 3600}))
    req = urllib.request.Request(url, headers=fetchmod.platform_headers(token))
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"[校验抓取 HTTP {e.code}] {url}")
    except urllib.error.URLError as e:
        raise SystemExit(f"[校验抓取网络错误] {url}: {e.reason}")
    if body[:2] != b"PK":
        raise SystemExit(f"[校验抓取异常] 响应不是导出 zip: {body[:200]!r}")
    try:
        doc = calcmod.parse_export_zip(body, source=f"live {date.isoformat()}")
    except ValueError as e:
        raise SystemExit(f"[校验抓取异常] {e}")

    hour_tokens: dict = {}
    hour_costs: dict = {}
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        for n in zf.namelist():
            base = n.rsplit("/", 1)[-1]
            text = zf.read(n).decode("utf-8-sig", "replace")
            ht, hc = collect_hour_rows(text, "") if "amount" in base else ({}, {})
            if "cost" in base:
                ht, hc = {}, collect_hour_rows("", text)[1]
            merge_hour_maps(hour_tokens, ht)
            merge_hour_maps(hour_costs, hc, is_cost=True)
    return doc, hour_tokens, hour_costs


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------

def _fmt(v, cur: str) -> str:
    return f"{v:,.4f}" if cur == "USD" else f"{v:,.4f}"


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="verify_usage.py",
        description="DeepSeek 用量校验：平台实际扣费 vs 价格表重算（逐日；有小时级数据则逐小时）",
        epilog="示例: python verify_usage.py --usage D:/SUNDRY/deepseek-usage\n"
               "      python verify_usage.py --live --secrets secrets.json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--usage", nargs="*", default=None, metavar="PATH",
                    help="校验的数据：usage JSON / 导出 zip / CSV / 目录；多个输入自动合并（日级核对）")
    ap.add_argument("--live", action="store_true",
                    help="实时抓取 24h 窗口（小时级）逐小时核对；--date 指定日期，缺省今天")
    ap.add_argument("--date", default=None, metavar="YYYY-MM-DD", help="配合 --live 使用")
    ap.add_argument("--session-token", default=None)
    ap.add_argument("--secrets", default=None, help="secrets.json（含 session_token）")
    ap.add_argument("--pricing", default=str(calcmod.DEFAULT_PRICING))
    ap.add_argument("--currency", choices=["CNY", "USD"], default=None)
    args = ap.parse_args()

    if not args.usage and not args.live:
        ap.error("至少需要 --usage 或 --live 之一")

    pricing = calcmod.load_pricing(Path(args.pricing))
    boundary = boundary_date(pricing)

    docs = []
    hour_tokens: dict = {}
    hour_costs: dict = {}
    if args.usage:
        docs = [calcmod.load_usage_input(Path(p)) for p in args.usage]
        ht, hc = collect_hourly([Path(p) for p in args.usage])
        merge_hour_maps(hour_tokens, ht)
        merge_hour_maps(hour_costs, hc, is_cost=True)

    if args.live:
        token = args.session_token or os.environ.get("DEEPSEEK_SESSION_TOKEN")
        if args.secrets and not token:
            token = fetchmod.load_secrets(Path(args.secrets)).get("session_token")
        if not token:
            raise SystemExit("缺少会话令牌：请用 --session-token、--secrets 或环境变量 DEEPSEEK_SESSION_TOKEN 提供")
        if args.date:
            try:
                date = datetime.date.fromisoformat(args.date)
            except ValueError:
                raise SystemExit(f"--date 格式应为 YYYY-MM-DD: {args.date}")
        else:
            date = datetime.date.today()
        print(f"实时抓取 {date.isoformat()} 的 24h 窗口（小时级）…")
        doc, ht, hc = fetch_live_day(token, date)
        docs.append(doc)
        merge_hour_maps(hour_tokens, ht)
        merge_hour_maps(hour_costs, hc, is_cost=True)

    merged = calcmod.merge_usage_docs(docs, source=", ".join(args.usage or ["live"]))
    currency = (args.currency or merged.get("currency") or "CNY").upper()
    if currency not in pricing["currencies"]:
        currency = "CNY"
    cur = pricing["currencies"][currency]
    sym = cur["symbol"]

    print("=" * 96)
    print("DeepSeek 用量校验 —— 实际扣费 vs 价格表重算")
    print(f"  调价日: {boundary} 00:00（北京时间）之前按旧价核对；之后按新价核对")
    if merged.get("files"):
        shown = [f for f in merged["files"] if f][:3]
        print(f"  数据来源: {', '.join(shown)}" + (" …" if len(merged["files"]) > 3 else ""))
    print("=" * 96)

    daily = merged["daily"]
    fails = 0
    checked = 0
    skipped = 0

    # ── 逐日核对 ──
    print()
    print("【一、逐日核对】")
    print(f"  {'日期':<12} {'模型':<20}{'实际扣费':>12}{'旧价重算':>12}{'新价区间(低~高)':>24}  结果")
    print("  " + "-" * 92)
    pre_act = pre_old = 0.0
    post_act = post_lo = post_hi = 0.0
    for date in sorted(daily):
        for model in sorted(daily[date]):
            v = daily[date][model]
            if model not in cur["old"]:
                skipped += 1
                print(f"  {date:<12}{model:<20}{'—':>12}{'—':>12}{'—':>24}  跳过（无价格）")
                continue
            tokens = {c: v.get(c, 0) for c in calcmod.COMPONENTS}
            r = check_day(date, model, tokens, v.get("cost"), cur, boundary)
            if r["status"] == "skip":
                skipped += 1
                continue
            checked += 1
            if r["status"] == "fail":
                fails += 1
            if date < boundary:
                pre_act += r["cost"] or 0.0
                pre_old += r["old"]
                band = "—"
                result = "✓ 一致" if r["status"] == "ok" else f"✘ 差 {r['diff']:+.6f}"
            else:
                post_act += r["cost"] or 0.0
                post_lo += r["lo"]
                post_hi += r["hi"]
                band = f"{r['lo']:.4f} ~ {r['hi']:.4f}"
                if r["status"] == "ok_band":
                    near = ""
                    if abs((r["cost"] or 0) - r["lo"]) <= EPS:
                        near = "，≈低谷"
                    elif abs((r["cost"] or 0) - r["hi"]) <= EPS:
                        near = "，≈高峰"
                    result = f"✓ 在区间内{near}"
                else:
                    result = "✘ 超出区间"
            print(f"  {date:<12}{model:<20}{(r['cost'] or 0):>12,.4f}{r['old']:>12,.4f}{band:>24}  {result}")
    if skipped:
        print(f"  （跳过 {skipped} 项：无价格或无实际扣费明细）")

    # ── 逐小时核对 ──
    print()
    print("【二、逐小时核对】")
    if not hour_tokens:
        print("  无小时级数据：平台页面手动导出的 zip 与已完成月份接口只有日级；")
        print("  逐小时核对请用 --live（实时抓取当天 24h 窗口）。")
    else:
        print(f"  {'日期':<12} {'时':>2}  {'模型':<20}{'实际扣费':>12}{'时段重算':>12}{'差':>12}  时段/结果")
        print("  " + "-" * 92)
        h_checked = h_fail = h_no_cost = 0
        for k in sorted(hour_tokens):
            date, hour, model = k
            if model not in cur["old"]:
                continue
            cost = hour_costs.get(k)
            if cost is None:
                h_no_cost += 1
                continue
            r = check_hour(date, hour, model, hour_tokens[k], cost, cur)
            h_checked += 1
            if r["status"] == "fail":
                h_fail += 1
                fails += 1
            mark = "✓" if r["status"] == "ok" else "✘"
            print(f"  {date:<12} {hour:>2}  {model:<20}{r['cost']:>12,.4f}{r['est']:>12,.4f}{r['diff']:>+12,.6f}"
                  f"  {r['period']} {mark}")
        print(f"  小时核对 {h_checked} 项，不一致 {h_fail} 项" + (f"，无小时扣费明细 {h_no_cost} 项" if h_no_cost else ""))
        if args.live and args.usage and hour_tokens:
            print("  注意：--live 抓取的当天与 --usage 中同一天的数据会在「逐日核对」里重复计入；")
            print("        「逐小时核对」只来自 24h 窗口，不受影响。")

    # ── 汇总 ──
    print()
    print("【三、汇总】")
    pre_ok = abs(pre_act - pre_old) <= EPS
    print(f"  调价日前（< {boundary}）: 实际 {sym}{_fmt(pre_act, currency)} vs 旧价重算 "
          f"{sym}{_fmt(pre_old, currency)} → {'✓ 一致' if pre_ok else f'✘ 差 {pre_act - pre_old:+.4f}'}")
    if post_lo or post_hi or post_act:
        in_band = post_lo - EPS <= post_act <= post_hi + EPS
        pos = ""
        if in_band:
            if abs(post_act - post_lo) <= EPS:
                pos = "（贴近低谷）"
            elif abs(post_act - post_hi) <= EPS:
                pos = "（贴近高峰）"
            else:
                pos = "（区间中间）"
        print(f"  调价日起（≥ {boundary}）: 实际 {sym}{_fmt(post_act, currency)}，新价区间 "
              f"[{sym}{_fmt(post_lo, currency)}, {sym}{_fmt(post_hi, currency)}] → "
              f"{'✓ 在区间内' + pos if in_band else '✘ 超出区间'}")
    verdict = "全部通过 ✔" if fails == 0 else f"存在 {fails} 处不一致 ✘"
    print(f"  结论: {verdict}（逐日 {checked} 项）")

    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
