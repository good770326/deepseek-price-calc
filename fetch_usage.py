#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DeepSeek 开放平台数据抓取工具

子命令:
  balance  用 API Key 查询账户余额（官方公开接口）
  usage    用平台会话令牌抓取用量明细 —— 调用平台的「用量导出」接口
           （api/v0/usage/export，准实时、按北京时间分日/小时），
           输出 calc.py 可直接使用的 usage JSON

为什么用导出接口而不是 usage/amount？
  平台月汇总接口（api/v0/usage/amount | cost）按 UTC 日聚合（即北京时间
  08:00 为日界），且当天的数据要等结算后才出现（滞后数小时甚至更久），
  会让人误以为"今天没用量"。导出接口按北京自然日、准实时（约几分钟延迟），
  今天的数据也能拿到小时级明细。

凭证优先级: 命令行参数 > --secrets 文件 > 环境变量
  API Key:      --api-key / 环境变量 DEEPSEEK_API_KEY
  会话令牌:     --session-token / 环境变量 DEEPSEEK_SESSION_TOKEN
  secrets 文件: {"api_key": "...", "session_token": "..."}

用法示例:
  python fetch_usage.py balance --api-key sk-xxx
  python fetch_usage.py usage --session-token xxx --months 2026-08 2026-07
  python fetch_usage.py usage --secrets secrets.json --out usage.json
  python fetch_usage.py usage --secrets secrets.json --all        # 拉取全部可用月份（自首次充值的 2026-05 起）
  python fetch_usage.py usage --secrets secrets.json --all --start-month 2026-01

平台「用量」页手动导出的 usage_data_*.zip 无需本工具，可直接交给 calc.py 计算：
  python calc.py --usage D:/SUNDRY/deepseek-usage
"""
from __future__ import annotations

import argparse
import datetime
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent

import calc as calcmod  # noqa: E402  平台导出 zip/CSV 的共用解析实现

API_BASE = "https://api.deepseek.com"
PLATFORM_BASE = "https://platform.deepseek.com"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")

TZ = 8 * 3600  # 北京时间 +08:00


def http_json(url: str, headers: dict, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        if e.code == 401:
            raise SystemExit(f"[401] 凭证无效或已过期: {url}\n{detail}")
        if e.code == 429:
            raise SystemExit(f"[429] 请求过于频繁，请稍后再试: {url}")
        raise SystemExit(f"[HTTP {e.code}] {url}\n{detail}")
    except urllib.error.URLError as e:
        raise SystemExit(f"[网络错误] {url}: {e.reason}")
    try:
        return json.loads(body.decode("utf-8"))
    except json.JSONDecodeError:
        raise SystemExit(f"[解析失败] {url} 返回的不是 JSON: {body[:300]!r}")


def platform_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "x-app-version": "1.0.0",
        "Accept": "*/*",
        "Referer": "https://platform.deepseek.com/usage",
        "Origin": "https://platform.deepseek.com",
        "User-Agent": UA,
    }


def to_ts(dt: datetime.datetime) -> int:
    """北京时间 naive datetime -> unix 秒（接口要求 start/end 对齐整点/日界）。"""
    return int(dt.replace(tzinfo=datetime.timezone.utc).timestamp()) - TZ


def fetch_export(token: str, start: datetime.datetime, end: datetime.datetime,
                 timeout: int = 90, retries: int = 3) -> dict:
    """调用 api/v0/usage/export，返回 {date: {model: {input_cache_hit, input_cache_miss,
    output, cost}}}。start/end 为北京时间。窗口规则（平台限制）：
       - 窗口 ≤ 24h：小时级明细（今天的数据用这个）；
       - 窗口跨多日：start/end 必须对齐日界（当天 00:00），返回日级明细。

    网络层对瞬时故障（连接被远程关闭/重置、超时等）自动重试 retries 次；
    4xx/5xx 等确定性错误不重试，直接报错。"""
    url = (f"{PLATFORM_BASE}/api/v0/usage/export?"
           + urllib.parse.urlencode({"start": to_ts(start), "end": to_ts(end), "tz": TZ}))
    body: bytes | None = None
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=platform_headers(token))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
            break
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            if e.code == 401:
                raise SystemExit(f"[401] 凭证无效或已过期: {url}\n{detail}")
            if e.code == 429:
                raise SystemExit(f"[429] 请求过于频繁，请稍后再试: {url}")
            raise SystemExit(f"[导出接口 HTTP {e.code}] {url}\n{detail}")
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            # 远程关闭连接(RemoteDisconnected/IncompleteRead)、连接重置、超时等 → 重试
            last_err = e
            if attempt + 1 < retries:
                time.sleep(2 * (attempt + 1))
    if body is None:
        raise SystemExit(f"[导出接口网络错误] {url}\n{last_err}")
    if body[:2] != b"PK":
        raise SystemExit(f"[导出接口异常] {url}\n返回: {body[:200]!r}")

    # 解析逻辑与 calc.py 共用（平台「用量」页手动导出的 zip 也是同一格式）
    try:
        doc = calcmod.parse_export_zip(body, source=f"export {start.date()} ~ {end.date()}")
    except ValueError as e:
        raise SystemExit(f"[导出接口异常] 响应不是有效的导出 zip: {e}")
    return doc["daily"]


def cmd_balance(args) -> int:
    key = args.api_key or os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise SystemExit("缺少 API Key：请用 --api-key、--secrets 或环境变量 DEEPSEEK_API_KEY 提供")
    headers = {"Accept": "application/json", "Authorization": f"Bearer {key}"}
    data = http_json(f"{API_BASE}/user/balance", headers)
    print("账户余额（官方接口 /user/balance）:")
    infos = data.get("balance_infos") or []
    if not infos:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    for info in infos:
        print(f"  币种: {info.get('currency')}")
        print(f"  总余额: {info.get('total_balance')}")
        print(f"    充值余额: {info.get('topped_up_balance')}")
        print(f"    赠送余额: {info.get('granted_balance')}")
    print(f"  账户可用: {data.get('is_available')}")
    if args.out:
        Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  已保存: {args.out}")
    return 0


def next_month(y: int, m: int) -> tuple:
    return (y + 1, 1) if m == 12 else (y, m + 1)


def fetch_month(token: str, y: int, m: int, today: datetime.date) -> dict:
    """抓取某月用量：已完成月份走整月日级窗口；当前月份 = 已完成日 + 今天（小时级、准实时）。"""
    first = datetime.datetime(y, m, 1)
    ny, nm = next_month(y, m)
    if (y, m) == (today.year, today.month):
        # 当前月：已完成日（1 号 ~ 昨天，日级窗口）
        days = {}
        if today.day > 1:
            days = fetch_export(token, first, datetime.datetime(y, m, today.day))
        # 今天：00:00 -> 明天 00:00（24h 窗口，含进行中的小时；平台按北京日返回）
        today_start = datetime.datetime(y, m, today.day)
        today_rows = fetch_export(token, today_start, today_start + datetime.timedelta(days=1))
        for d, models in today_rows.items():
            if d <= today.isoformat():
                days.setdefault(d, {}).update(models)
    else:
        # 已完成月份：整月窗口（对齐日界，返回日级明细）
        days = fetch_export(token, first, datetime.datetime(ny, nm, 1))
    return days


def fetch_all_usage(token: str, start: tuple, today: datetime.date) -> dict:
    """抓取自 start 月（含）到当前月（含）的全部用量（北京自然日）。

    已完成月份走一个跨月日级大窗口（start 月 1 号 00:00 ~ 本月 1 号 00:00，对齐日界），
    当前月复用 fetch_month（已完成日 + 今天的小时级明细）。
    若大窗口失败（超限、连接被关闭等），自动逐月回退；个别月份反复失败只跳过并告警，
    不中断整个抓取。"""
    first = datetime.datetime(start[0], start[1], 1)
    cur_first = datetime.datetime(today.year, today.month, 1)
    days: dict = {}
    if first < cur_first:
        try:
            days = fetch_export(token, first, cur_first)
        except SystemExit as e:
            print(f"  [提示] 大窗口抓取未成功（{str(e)[:120]}），改为逐月抓取…")
            y, m = start
            while (y, m) < (today.year, today.month):
                try:
                    days.update(fetch_month(token, y, m, today))
                except SystemExit as e:
                    print(f"  [警告] {y}-{m:02d} 抓取失败，已跳过（{str(e)[:100]}）")
                y, m = next_month(y, m)
    if (start[0], start[1]) <= (today.year, today.month):
        try:
            days.update(fetch_month(token, today.year, today.month, today))
        except SystemExit as e:
            print(f"  [警告] 当前月抓取失败，已跳过（{str(e)[:100]}）")
    return days


def cmd_usage(args) -> int:
    token = args.session_token or os.environ.get("DEEPSEEK_SESSION_TOKEN")
    if not token:
        raise SystemExit("缺少会话令牌：请用 --session-token、--secrets 或环境变量 DEEPSEEK_SESSION_TOKEN 提供"
                         "\n获取方法见 README.md「获取会话令牌」一节")

    months = []
    for spec in args.months:
        y, m = (int(x) for x in spec.split("-"))
        months.append((y, m))
    if not months:
        today = datetime.date.today()
        months = [(today.year, today.month)]

    today = datetime.date.today()
    daily_all: dict = {}
    if args.all:
        start = (int(x) for x in (args.start_month or "2026-05").split("-"))
        sy, sm = start
        if (sy, sm) > (today.year, today.month):
            raise SystemExit(f"--start-month {sy}-{sm:02d} 晚于当前月份，无需抓取")
        print(f"抓取全部可用用量（{sy}-{sm:02d} ~ {today.year}-{today.month:02d}）…")
        days_all = fetch_all_usage(token, (sy, sm), today)
        for date in sorted(days_all):
            daily_all.setdefault(date[:7], {})[date] = days_all[date]
    else:
        for y, m in months:
            daily_all[f"{y}-{m:02d}"] = fetch_month(token, y, m, today)
    months = [tuple(int(x) for x in k.split("-")) for k in sorted(daily_all)]
    if not daily_all:
        raise SystemExit("没有抓到任何用量数据：请检查会话令牌是否有效、月份范围是否正确。")

    # 聚合为 calc.py 的 usage 格式
    models: dict = {}
    for month_key, days in daily_all.items():
        for date, per_model in days.items():
            for model, d in per_model.items():
                slot = models.setdefault(model, {"input_cache_hit": 0, "input_cache_miss": 0,
                                                 "output": 0, "actual_cost": 0.0})
                slot["input_cache_hit"] += d.get("input_cache_hit", 0)
                slot["input_cache_miss"] += d.get("input_cache_miss", 0)
                slot["output"] += d.get("output", 0)
                slot["actual_cost"] = round(slot["actual_cost"] + d.get("cost", 0.0), 6)

    usage_doc = {
        "currency": (args.currency or "CNY").upper(),
        "source": "platform.deepseek.com /api/v0/usage/export",
        "months": [f"{y}-{m:02d}" for y, m in months],
        "models": models,
        "daily": daily_all,
    }

    out_path = Path(args.out) if args.out else (
        HERE / f"usage_{months[0][0]}-{months[0][1]:02d}.json" if len(months) == 1 else HERE / "usage_combined.json"
    )
    out_path.write_text(json.dumps(usage_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n用量汇总已保存: {out_path}")

    if args.daily_out:
        daily_path = Path(args.daily_out)
        daily_path.write_text(json.dumps(daily_all, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"逐日明细已保存: {daily_path}")

    print("\n模型用量汇总（缓存命中/未命中/输出 tokens，实际扣费）:")
    for model, s in sorted(models.items()):
        print(f"  {model}: hit {s['input_cache_hit']:,} | miss {s['input_cache_miss']:,} | "
              f"out {s['output']:,} | 实际扣费 {s['actual_cost']}")
    print(f"\n下一步: python calc.py --usage {out_path.name}")
    return 0


def load_secrets(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"secrets 文件不存在: {path}")
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def main() -> int:
    ap = argparse.ArgumentParser(description="DeepSeek 平台数据抓取")
    sub = ap.add_subparsers(dest="command", required=True)

    pb = sub.add_parser("balance", help="查询账户余额（官方 API Key）")
    pb.add_argument("--api-key", default=None)
    pb.add_argument("--secrets", default=None)
    pb.add_argument("--out", default=None)
    pb.set_defaults(func=cmd_balance)

    pu = sub.add_parser("usage", help="抓取用量明细（平台会话令牌，导出接口，准实时）")
    pu.add_argument("--session-token", default=None)
    pu.add_argument("--secrets", default=None)
    pu.add_argument("--months", nargs="*", default=[], metavar="YYYY-MM", help="月份列表，如 2026-08 2026-07；缺省为本月")
    pu.add_argument("--all", action="store_true",
                    help="拉取全部可用月份（自 --start-month 起至当前月，已完成月份一次大窗口、失败自动逐月回退）")
    pu.add_argument("--start-month", default=None, metavar="YYYY-MM",
                    help="配合 --all 使用：最早月份（缺省 2026-05，即账户首次充值月份）")
    pu.add_argument("--currency", choices=["CNY", "USD"], default=None, help="平台扣费币种（缺省 CNY）")
    pu.add_argument("--out", default=None, help="汇总 usage JSON 输出路径")
    pu.add_argument("--daily-out", default=None, help="逐日明细 JSON 输出路径（可选）")
    pu.set_defaults(func=cmd_usage)

    args = ap.parse_args()

    if args.secrets:
        secrets = load_secrets(Path(args.secrets))
        if getattr(args, "api_key", None) is None:
            args.api_key = secrets.get("api_key")
        if getattr(args, "session_token", None) is None:
            args.session_token = secrets.get("session_token")

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
