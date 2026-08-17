# DeepSeek 调价前后价格计算器

用账户实际 API 用量对比 DeepSeek **调整前价格**与 **2026-08-17 起的新峰谷价格**，估算费用与涨价倍数。
支持 flash / pro 分开算与合并算，可直接读取平台「用量」页导出的文件。

- 零依赖：Python 3.8+ 标准库即可；图形界面单文件 HTML，双击即开、离线可用
- 三种用量来源：平台导出的 zip / CSV / 目录、`fetch_usage.py` 自动抓取、手动 JSON；多个输入自动合并
- 双币种 CNY / USD；小时级数据自动启用按时段精确计算

价格基准：官方定价页（`pricing.json` 内置 2026-08-14 抓取的官方数字）。新价格峰谷计价：
高峰 = 北京时间 **09:00–12:00、14:00–18:00**（每天 7 小时），低谷价 = 高峰价一半。

## 快速开始

```powershell
# ① 平台「用量」页按月导出 zip，都放进一个目录（如 D:\SUNDRY\deepseek-usage）
# ② 计算（默认合并计算 flash + pro）：
python calc.py --usage D:\SUNDRY\deepseek-usage
```

## 用法

### 1. 用量数据（三选一）

**A. 平台导出（推荐，最简单）**：platform.deepseek.com → 用量 → 选月份 → 导出，得到
`usage_data_YYYY-MM-DD_YYYY-MM-DD.zip`。直接传 zip、解压出的 CSV 或所在目录：

```powershell
python calc.py --usage usage_data_2026-08-01_2026-08-17.zip      # 单个 zip
python calc.py --usage D:\SUNDRY\deepseek-usage                  # 目录：一次算完其中全部 zip
python calc.py --usage usage_data_2026-06-01_2026-06-30.zip usage_data_2026-07-01_2026-07-31.zip  # 多文件合并
```

**B. 自动抓取**（需要平台登录会话令牌，获取方法见文末）：

```powershell
python fetch_usage.py balance --api-key sk-xxxx                 # 查余额
python fetch_usage.py usage --session-token xxxx --all          # 抓全部月份 → usage_combined.json
python calc.py --usage usage_combined.json
```

**C. 手动录入**：复制 `usage.template.json` 为 `usage.json`，填入缓存命中 / 未命中 / 输出
tokens（可选 `actual_cost` 实际扣费、`hourly` 按时段细分），然后
`python calc.py --usage usage.json`。模型名可写别名：`flash`、`pro`、`deepseek-chat`、`deepseek-reasoner`。

### 2. 分开算 / 合并算

```powershell
python calc.py --usage <数据>                  # 合并：flash + pro 一起算（默认）
python calc.py --usage <数据> --model flash    # 只算 flash
python calc.py --usage <数据> --model pro      # 只算 pro
python calc.py --usage <数据> --split          # 逐模型各出一份报告，最后合并
python calc.py --usage <数据> --json           # JSON 输出（脚本处理用）
```

### 3. 校验实际扣费（verify_usage.py）

把「平台实际扣费」与「tokens × 价格表重算」逐日对比（有小时级数据则逐小时），
核对价格表与口径是否准确。**退出码 0 = 全部通过，1 = 存在不一致**，可放进脚本/CI：

```powershell
python verify_usage.py --usage D:\SUNDRY\deepseek-usage              # 校验已有数据（日级）
python verify_usage.py --live --secrets secrets.json                 # 实时抓当天 24h 窗口，逐小时校验
python verify_usage.py --live --secrets secrets.json --date 2026-08-17   # 指定日期
python verify_usage.py --usage D:\SUNDRY\deepseek-usage --live --secrets secrets.json   # 日级 + 当天小时级一起
```

校验口径：调价日（2026-08-17，见 `pricing.json` 的 `effective_date_beijing`）**之前**
按旧价核对，应精确一致；**当天起**按新价核对，实际扣费应落在 [全低谷, 全高峰] 区间内；
有小时级数据时逐小时按时段单价核对，应精确一致。

> **数据粒度**：平台页面**手动导出的 zip 只有日级**——调价日之后只能核对「是否落在
> 新价区间内」，无法确认峰谷细分；已完成月份的接口也只返回日级。**只有导出接口的
> ≤24h 窗口才有小时级明细**，即 `--live` 实时抓取（或当天的小时级导出文件），
> 才能逐小时精确核对。`--live` 与 `--usage` 同时用时，当天数据在「逐日核对」里会
> 重复计入（逐小时表不受影响），建议当天只做逐小时核对时单独用 `--live`。

### 4. 图形界面

浏览器打开 `calculator.html`：模型筛选「全部 / Flash / Pro」、日期滑窗与预设、逐天/有数据天
模式、六套换肤。它是 `build_web.py` 的生成物（内嵌你的用量数据，勿提交仓库），数据更新后重建：

```powershell
python build_web.py --usage D:\SUNDRY\deepseek-usage   # 用导出文件
python build_web.py                                    # 或读 fetched_daily.json
```

### 参数速查

| 工具 | 参数 | 说明 |
|---|---|---|
| calc.py | `--usage PATH ...` | **必填**。用量：JSON / zip / CSV / 目录，多输入合并 |
| | `--model NAME` | 只算某模型，可多次指定（别名 flash / pro / v4-flash / deepseek-chat …） |
| | `--split` | 逐模型分别计算，最后合并 |
| | `--json` | 输出 JSON 而非文本报告 |
| | `--currency CNY\|USD` | 币种（默认取数据里的 currency，缺省 CNY） |
| | `--pricing FILE` | 价格表文件（缺省 pricing.json） |
| fetch_usage.py | `balance --api-key sk-xxx` | 查账户余额 |
| | `usage --session-token x --months 2026-08 2026-07` | 抓指定月份用量 |
| | `usage --secrets secrets.json --all [--start-month 2026-05]` | 抓全部月份；`--out` / `--daily-out` 指定输出 |
| build_web.py | `--usage PATH ...` / `--out FILE` | 重建网页（缺省读 fetched_daily.json） |
| verify_usage.py | `--usage PATH ...` | 校验实际扣费 vs 价格表重算（逐日；日级数据到此为止） |
| | `--live [--date YYYY-MM-DD]` + `--session-token`/`--secrets` | 实时抓 24h 窗口，逐小时校验 |

凭证优先级：命令行参数 > `--secrets` 文件 > 环境变量（`DEEPSEEK_API_KEY` / `DEEPSEEK_SESSION_TOKEN`）。

### 会话令牌（方式 B 需要）

登录 platform.deepseek.com 后按 F12 → Network → 打开「用量」页 → 找到
`api/v0/usage/export` 请求 → Request Headers 中复制 `Authorization: Bearer …` 后的令牌。
令牌等同登录凭证，勿泄露、勿提交仓库，用完退出登录使其失效。

## 计算口径

- 日级用量无法区分峰谷 → 结果给出区间：**全低谷（下限）～ 全高峰（上限）**及对应涨价倍数
- 有小时级数据（当天导出 / usage JSON 的 `hourly` 字段）→ 额外给出**按时段精确**值
- 导出文件里的 cost 列（平台实际扣费）自动读取，用于校验旧价计算；更完整的
  逐日/逐小时核对见 `verify_usage.py`

## 测试与开源

```powershell
python -m unittest tests.test_calc tests.test_verify -v             # 单元测试
python build_web.py --usage sample_usage.json && node web/smoke.js # 网页冒烟测试
```

MIT 协议。`.gitignore` 已排除 `secrets.json`、导出 zip、个人用量 JSON 与生成的
`calculator.html`，提交前请确认仓库里不含个人数据。

> 免责声明：价格以官方定价页 <https://api-docs.deepseek.com/quick_start/pricing/> 为准，本工具仅为估算。
