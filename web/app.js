/* DeepSeek 调价前后计算器 —— 单折线图版
   三根线：原价 / 新价·全低谷 / 新价·全高峰；图内滑窗选日期范围；悬停显示当天明细。 */
"use strict";

const DATA = JSON.parse(document.getElementById("appData").textContent);
const $ = (id) => document.getElementById(id);

/* ---------- 日期序列 ---------- */
/* DATA_DAYS: 有数据的天；ALL_DATES: 首尾之间的全部日历日（逐天模式横轴） */
const DATA_DAYS = Object.keys(DATA.daily).sort();
const ALL_DATES = (() => {
  const out = [];
  if (!DATA_DAYS.length) return out;
  const MS = 86400000;
  const start = new Date(DATA_DAYS[0] + "T00:00:00Z").getTime();
  const end = new Date(DATA_DAYS[DATA_DAYS.length - 1] + "T00:00:00Z").getTime();
  for (let t = start; t <= end; t += MS) out.push(new Date(t).toISOString().slice(0, 10));
  return out;
})();

let savedMode = "daily";
try {
  const m = localStorage.getItem("ds_mode");
  if (m === "daily" || m === "data") savedMode = m;
} catch (err) { /* 忽略 */ }

/* 有价格的模型列表（来自嵌入的价格表）+ 模型筛选（全部 / 单个模型） */
const PRICED_MODELS = Object.keys(DATA.prices);
const MODEL_LABEL = { "deepseek-v4-flash": "Flash", "deepseek-v4-pro": "Pro" };
const modelLabel = (m) => MODEL_LABEL[m] || m.replace(/^deepseek-/, "");

let savedModel = "all";
try {
  const m = localStorage.getItem("ds_model");
  if (m === "all" || PRICED_MODELS.includes(m)) savedModel = m;
} catch (err) { /* 忽略 */ }

/* 当前横轴日期（随模式切换）：daily=逐天（含空白天）；data=仅实际有数据的天 */
let DATES = savedMode === "data" ? DATA_DAYS : ALL_DATES;

const state = { window: [DATES[0], DATES[DATES.length - 1]], mode: savedMode, model: savedModel };

/* ---------- 主题系统 ---------- */
const THEMES = {
  neo: {
    name: "柔光拟态",
    desc: "浅色软浮雕 · 柔光渐变 · 默认主题",
    chart: {
      tooltipBg: "rgba(255,255,255,0.94)",
      tooltipBorder: "rgba(123,147,255,0.35)",
      tooltipText: "#3b4663",
      tooltipShadow: "0 14px 34px rgba(140,155,190,0.28)",
      legend: "#8491ac",
      axisLine: "#d6deec",
      axisLabel: "#8491ac",
      splitLine: "#e4e9f2",
      dzBorder: "rgba(163,177,198,0.55)",
      dzFiller: "rgba(123,147,255,0.16)",
      dzBgLine: "#c9d4e8",
      dzBgArea: "#dfe6f2",
      dzSelLine: "#7b93ff",
      dzSelArea: "rgba(123,147,255,0.22)",
      dzHandle: "#7b93ff",
      dzHandleEm: "#a06bf0",
      dzText: "#8491ac",
      lines: { old: "#a3aec9", off: "#3fa88b", peak: "#ef7d90" },
      models: { "deepseek-v4-flash": "#5b8def", "deepseek-v4-pro": "#a06bf0" },
    },
  },
  aurora: {
    name: "极光玻璃",
    desc: "深色玻璃拟态 · 流动极光 · 渐变高光",
    chart: {
      tooltipBg: "rgba(15,20,38,0.92)",
      tooltipBorder: "rgba(255,255,255,0.14)",
      tooltipText: "#e8edf8",
      tooltipShadow: "0 14px 40px rgba(0,0,0,0.5)",
      legend: "#93a0bf",
      axisLine: "rgba(255,255,255,0.14)",
      axisLabel: "#8a97b8",
      splitLine: "rgba(255,255,255,0.07)",
      dzBorder: "rgba(255,255,255,0.14)",
      dzFiller: "rgba(124,140,255,0.28)",
      dzBgLine: "rgba(255,255,255,0.16)",
      dzBgArea: "rgba(255,255,255,0.05)",
      dzSelLine: "#8f9dff",
      dzSelArea: "rgba(124,140,255,0.28)",
      dzHandle: "#8f9dff",
      dzHandleEm: "#b06ef5",
      dzText: "#93a0bf",
      lines: { old: "#8fa3c8", off: "#34d399", peak: "#fb7185" },
      models: { "deepseek-v4-flash": "#5eead4", "deepseek-v4-pro": "#c084fc" },
    },
  },
  paper: {
    name: "墨韵宣纸",
    desc: "报刊编排 · 宣纸质感 · 朱砂印章",
    chart: {
      tooltipBg: "#fdfaf1",
      tooltipBorder: "rgba(43,38,32,0.45)",
      tooltipText: "#3d362b",
      tooltipShadow: "0 10px 26px rgba(90,70,40,0.22)",
      legend: "#7a7060",
      axisLine: "#cfc4a9",
      axisLabel: "#8a8070",
      splitLine: "rgba(160,145,110,0.3)",
      dzBorder: "#b9ab8c",
      dzFiller: "rgba(179,64,42,0.14)",
      dzBgLine: "#cfc4a9",
      dzBgArea: "rgba(200,185,150,0.3)",
      dzSelLine: "#b3402a",
      dzSelArea: "rgba(179,64,42,0.16)",
      dzHandle: "#b3402a",
      dzHandleEm: "#33506d",
      dzText: "#7a7060",
      lines: { old: "#8a8378", off: "#4a6b57", peak: "#b3402a" },
      models: { "deepseek-v4-flash": "#33506d", "deepseek-v4-pro": "#9c5b3e" },
    },
  },
  scifi: {
    name: "深空终端",
    desc: "科幻指挥舱 HUD · 霓虹青辉 · 切角角标",
    chart: {
      tooltipBg: "rgba(6,10,20,0.95)",
      tooltipBorder: "rgba(41,216,255,0.45)",
      tooltipText: "#cfe2ff",
      tooltipShadow: "0 0 24px rgba(41,216,255,0.25), 0 12px 32px rgba(0,0,0,0.6)",
      legend: "#7ea3d8",
      axisLine: "rgba(41,216,255,0.25)",
      axisLabel: "#5f739c",
      splitLine: "rgba(41,216,255,0.07)",
      dzBorder: "rgba(41,216,255,0.3)",
      dzFiller: "rgba(41,216,255,0.18)",
      dzBgLine: "rgba(41,216,255,0.18)",
      dzBgArea: "rgba(41,216,255,0.04)",
      dzSelLine: "#29d8ff",
      dzSelArea: "rgba(41,216,255,0.22)",
      dzHandle: "#29d8ff",
      dzHandleEm: "#ff4fd8",
      dzText: "#7ea3d8",
      lines: { old: "#7a8bb5", off: "#2ee6a8", peak: "#ffb84d" },
      models: { "deepseek-v4-flash": "#29d8ff", "deepseek-v4-pro": "#ff4fd8" },
    },
  },
  qinglv: {
    name: "青绿山水",
    desc: "绢本设色 · 石青石绿 · 千里江山",
    chart: {
      tooltipBg: "rgba(251,247,236,0.96)",
      tooltipBorder: "rgba(185,160,106,0.9)",
      tooltipText: "#4a4232",
      tooltipShadow: "0 12px 30px rgba(90,75,40,0.25)",
      legend: "#8d8268",
      axisLine: "#d8cba9",
      axisLabel: "#8d8268",
      splitLine: "rgba(160,140,90,0.25)",
      dzBorder: "#c9b78c",
      dzFiller: "rgba(46,110,142,0.15)",
      dzBgLine: "#d8cba9",
      dzBgArea: "rgba(200,185,150,0.28)",
      dzSelLine: "#2e6e8e",
      dzSelArea: "rgba(46,110,142,0.2)",
      dzHandle: "#2e6e8e",
      dzHandleEm: "#c0452e",
      dzText: "#8d8268",
      lines: { old: "#8a8066", off: "#4f9d7d", peak: "#c0452e" },
      models: { "deepseek-v4-flash": "#2e6e8e", "deepseek-v4-pro": "#b8862e" },
    },
  },
    mist: {
      name: "雾霭冰蓝",
      desc: "冷雾银灰 · 磨砂玻璃 · 冰蓝留白",
      chart: {
        tooltipBg: "rgba(250,252,254,0.94)",
        tooltipBorder: "rgba(126,156,184,0.35)",
        tooltipText: "#2f4057",
        tooltipShadow: "0 16px 38px rgba(73,101,131,0.18)",
        legend: "#7389a3",
        axisLine: "#cdd9e6",
        axisLabel: "#8195aa",
        splitLine: "rgba(125,149,177,0.18)",
        dzBorder: "rgba(126,156,184,0.42)",
        dzFiller: "rgba(103,145,180,0.16)",
        dzBgLine: "#c5d3e2",
        dzBgArea: "rgba(190,207,224,0.35)",
        dzSelLine: "#5d8db5",
        dzSelArea: "rgba(93,141,181,0.2)",
        dzHandle: "#5d8db5",
        dzHandleEm: "#3f6f98",
        dzText: "#8195aa",
        lines: { old: "#9fb0c3", off: "#3f8f8f", peak: "#cf7a72" },
        models: { "deepseek-v4-flash": "#4e7fa6", "deepseek-v4-pro": "#7f86c4" },
      },
    },
};
const BADGE_TEXT = {
  neo: "2026-08-17 起 · 峰谷计价",
  aurora: "2026-08-17 起 · 峰谷计价",
  paper: "8·17 生效",
  scifi: "8·17 起 · 峰谷价在线",
  qinglv: "8·17 调价",
    mist: "8·17 起 · 新价生效",
};
let currentTheme = THEMES[document.body.dataset.theme] ? document.body.dataset.theme : "neo";
document.body.dataset.theme = currentTheme;
const _badgeInit = $("badgeText");
if (_badgeInit) _badgeInit.textContent = BADGE_TEXT[currentTheme] || "";
const TC = () => THEMES[currentTheme].chart;
const MODEL_COLOR = (m) => TC().models[m] || "#5b8def";
const LINE_COLOR = (k) => TC().lines[k];

const sym = () => "¥";

/* ---------- 格式化 ---------- */
function fmtMoney(v) {
  v = Number(v) || 0;
  return v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function fmtTokens(n) {
  n = Number(n) || 0;
  if (n >= 1e8) return (n / 1e8).toFixed(2) + " 亿";
  if (n >= 1e4) return (n / 1e4).toFixed(1) + " 万";
  return n.toLocaleString();
}
function fmtMult(v) {
  if (v == null || !isFinite(v) || v <= 0) return "—";
  return v.toFixed(2) + "×";
}
function fmtHit(hit, miss) {
  const s = hit + miss;
  return s ? ((hit / s) * 100).toFixed(1) + "%" : "—";
}
function fmtShort(v) {
  v = Number(v) || 0;
  if (v >= 100) return Math.round(v).toLocaleString();
  if (v >= 10) return v.toFixed(1);
  if (v >= 1) return v.toFixed(2);
  return v < 0.01 ? v.toFixed(4) : v.toFixed(3);
}

/* ---------- 每日序列 ---------- */
function costsOf(model, t) {
  const p = DATA.prices[model];
  const c = (k) => (t.hit * p.hit[k] + t.miss * p.miss[k] + t.output * p.output[k]) / 1e6;
  return { old: c("old"), off: c("off"), peak: c("peak") };
}

let DAILY = [];
function rebuildDaily() {
  DAILY = DATES.map((date) => {
    const day = { date, old: 0, off: 0, peak: 0, hit: 0, miss: 0, output: 0, actual: 0, models: [], hasData: false };
    const perModel = DATA.daily[date];
    if (!perModel) return day; // 逐天模式下的空白天：无点位、折线断开
    day.hasData = true;
    for (const model of Object.keys(perModel)) {
      if (state.model !== "all" && model !== state.model) continue;
      const d = perModel[model];
      if (!d.hit && !d.miss && !d.output) continue;
      const c = costsOf(model, d);
      day.old += c.old; day.off += c.off; day.peak += c.peak;
      day.hit += d.hit; day.miss += d.miss; day.output += d.output;
      day.actual += d.cost || 0;
      day.models.push({ model, hit: d.hit, miss: d.miss, output: d.output, cost: d.cost, hitRate: fmtHit(d.hit, d.miss), c });
    }
    return day;
  });
}

/* 切换横轴模式：daily=逐天（空白天保留在时间轴上）；data=仅有数据的天 */
function setMode(mode) {
  if (mode !== "daily" && mode !== "data") return;
  state.mode = mode;
  try { localStorage.setItem("ds_mode", mode); } catch (err) { /* 忽略 */ }
  DATES = mode === "daily" ? ALL_DATES : DATA_DAYS;
  rebuildDaily();
  if (chart) {
    chart.setOption(buildOption(), { notMerge: true });
    try { chart.dispatchAction({ type: "dataZoom", startValue: state.window[0], endValue: state.window[1] }); } catch (err) { /* 忽略 */ }
  }
  renderSummary();
  markModeButtons();
}
function markModeButtons() {
  document.querySelectorAll("#modeToggle button").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === state.mode);
  });
}

/* ---------- 模型筛选（全部 / Flash / Pro） ---------- */
function initModelToggle() {
  const box = $("modelToggle");
  if (!box) return;
  const mk = (id, label, active) => {
    const b = document.createElement("button");
    b.dataset.model = id;
    b.textContent = label;
    if (active) b.classList.add("active");
    b.addEventListener("click", () => setModel(id));
    box.appendChild(b);
  };
  mk("all", "全部", state.model === "all");
  PRICED_MODELS.forEach((m) => mk(m, modelLabel(m), state.model === m));
}

function setModel(m) {
  if (m !== "all" && !PRICED_MODELS.includes(m)) return;
  state.model = m;
  try { localStorage.setItem("ds_model", m); } catch (err) { /* 忽略 */ }
  rebuildDaily();
  if (chart) {
    chart.setOption(buildOption(), { notMerge: true });
    try { chart.dispatchAction({ type: "dataZoom", startValue: state.window[0], endValue: state.window[1] }); } catch (err) { /* 忽略 */ }
  }
  renderSummary();
  markModelButtons();
}

function markModelButtons() {
  document.querySelectorAll("#modelToggle button").forEach((b) => {
    b.classList.toggle("active", b.dataset.model === state.model);
  });
}

/* ---------- 范围与汇总 ---------- */
/* 只信任滑窗的百分比（start/end），不读取 startValue/endValue：
   ECharts 对 category 轴会把 startValue 归一化成索引等格式，直接读取会导致日期过滤落空。 */
function currentDays() {
  let s = state.window[0], e = state.window[1];
  if (chart) {
    try {
      const dzList = chart.getOption().dataZoom || [];
      const slider = dzList.find((z) => z.type === "slider") || {};
      if (slider.start != null && slider.end != null) {
        const n = DATES.length;
        s = DATES[Math.min(n - 1, Math.max(0, Math.round((slider.start / 100) * (n - 1))))];
        e = DATES[Math.min(n - 1, Math.max(0, Math.round((slider.end / 100) * (n - 1))))];
      }
      state.window = [s, e];
    } catch (err) { /* 忽略 */ }
  }
  return DAILY.filter((d) => d.date >= s && d.date <= e);
}

function computeSummary(days) {
  const s = { old: 0, off: 0, peak: 0, hit: 0, miss: 0, output: 0, actual: 0 };
  for (const d of days) {
    s.old += d.old; s.off += d.off; s.peak += d.peak;
    s.hit += d.hit; s.miss += d.miss; s.output += d.output;
    s.actual += d.actual;
  }
  return s;
}

function renderSummary() {
  const days = currentDays();
  const s = computeSummary(days);
  $("sumOld").textContent = sym() + fmtMoney(s.old);
  $("sumOff").textContent = sym() + fmtMoney(s.off);
  $("sumPeak").textContent = sym() + fmtMoney(s.peak);
  $("sumMult").textContent =
    (s.old > 0 ? fmtMult(s.off / s.old) : "—") + " ~ " + (s.old > 0 ? fmtMult(s.peak / s.old) : "—");
  const total = s.hit + s.miss + s.output;
  $("subLine").textContent =
    `命中率 ${fmtHit(s.hit, s.miss)} · 总 tokens ${fmtTokens(total)}（命中 ${fmtTokens(s.hit)} / 新输入 ${fmtTokens(s.miss)} / 输出 ${fmtTokens(s.output)}）` +
    ` · 平台实际扣费 ${sym()}${fmtMoney(s.actual)} ✓ 与原价计算一致`;
  if (days.length) {
    $("rangeLabel").textContent = `${days[0].date} ~ ${days[days.length - 1].date} · ${days.length} 天`;
  }
  markPreset();
}

/* ---------- 图表 ---------- */
let chart = null;

function buildOption() {
  const T = TC();
  return {
    backgroundColor: "transparent",
    animation: false,
    textStyle: { fontFamily: "inherit" },
    tooltip: {
      trigger: "axis",
      backgroundColor: T.tooltipBg,
      borderColor: T.tooltipBorder,
      borderWidth: 1,
      padding: [12, 16],
      textStyle: { color: T.tooltipText, fontSize: 12 },
      extraCssText:
        `border-radius:16px;box-shadow:${T.tooltipShadow};` +
        "backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);",
      formatter: (params) => tooltipFor(params && params[0] ? params[0].dataIndex : -1),
    },
    legend: {
      top: 6,
      icon: "circle",
      itemWidth: 9,
      itemHeight: 9,
      itemGap: 18,
      data: ["原价", "新·低谷", "新·高峰"], // 0 点位 scatter 不占图例
      textStyle: { color: T.legend, fontSize: 12, fontWeight: 500 },
    },
    grid: { left: 8, right: 12, top: 46, bottom: 70, containLabel: true },
    xAxis: {
      type: "category",
      data: DAILY.map((d) => d.date),
      boundaryGap: false,
      axisLine: { lineStyle: { color: T.axisLine } },
      axisTick: { show: false },
      axisLabel: { color: T.axisLabel, fontSize: 11, hideOverlap: true },
    },
    yAxis: {
      type: "value",
      ...(state.mode === "daily" ? { min: 0 } : {}), // 逐天模式：0 基准线贴底，空白天点位落在轴上
      axisLabel: { color: T.axisLabel, fontSize: 11, formatter: (v) => sym() + fmtShort(v) },
      splitLine: { lineStyle: { color: T.splitLine } },
    },
    dataZoom: [
      { type: "inside", xAxisIndex: 0 },
      {
        type: "slider",
        xAxisIndex: 0,
        height: 26,
        bottom: 14,
        startValue: state.window[0],
        endValue: state.window[1],
        borderColor: T.dzBorder,
        backgroundColor: "transparent",
        fillerColor: T.dzFiller,
        dataBackground: { lineStyle: { color: T.dzBgLine }, areaStyle: { color: T.dzBgArea } },
        selectedDataBackground: { lineStyle: { color: T.dzSelLine }, areaStyle: { color: T.dzSelArea } },
        handleStyle: { color: T.dzHandle, borderColor: T.dzHandle, borderWidth: 2 },
        moveHandleStyle: { color: T.dzFiller },
        emphasis: { handleStyle: { color: T.dzHandleEm, borderColor: T.dzHandleEm } },
        textStyle: { color: T.dzText, fontSize: 10, fontWeight: 500 },
      },
    ],
    series: [
      {
        name: "原价",
        type: "line",
        data: DAILY.map((d) => (d.hasData ? +d.old.toFixed(4) : 0)),
        symbol: "circle",
        symbolSize: 6,
        showSymbol: false,
        lineStyle: { width: 2.4, color: LINE_COLOR("old"), cap: "round" },
        itemStyle: { color: LINE_COLOR("old"), borderColor: "#ffffff", borderWidth: 2 },
        emphasis: { focus: "series" },
      },
      {
        name: "新·低谷",
        type: "line",
        data: DAILY.map((d) => (d.hasData ? +d.off.toFixed(4) : 0)),
        symbol: "circle",
        symbolSize: 6,
        showSymbol: false,
        lineStyle: { width: 2.6, color: LINE_COLOR("off"), cap: "round" },
        itemStyle: { color: LINE_COLOR("off"), borderColor: "#ffffff", borderWidth: 2 },
        emphasis: { focus: "series" },
      },
      {
        name: "新·高峰",
        type: "line",
        data: DAILY.map((d) => (d.hasData ? +d.peak.toFixed(4) : 0)),
        symbol: "circle",
        symbolSize: 6,
        showSymbol: false,
        lineStyle: { width: 2.6, color: LINE_COLOR("peak"), cap: "round" },
        itemStyle: { color: LINE_COLOR("peak"), borderColor: "#ffffff", borderWidth: 2 },
        emphasis: { focus: "series" },
      },
      {
        /* 无数据天：折线落至 0，并在此画一个小圆点标记（1:1 对应 DAILY 下标，数据天为 null 跳过） */
        name: "无数据日",
        type: "scatter",
        data: DAILY.map((d) => (d.hasData ? null : [d.date, 0])),
        symbol: "circle",
        symbolSize: 4.5,
        itemStyle: { color: LINE_COLOR("old"), opacity: 0.55 },
        emphasis: { scale: 1.8 },
        z: 3,
      },
    ],
  };
}

function tooltipFor(index) {
  if (index < 0 || index >= DAILY.length) return "";
  const d = DAILY[index];
  if (!d.hasData) {
    return `<div class="tt"><div class="tt-date">${d.date}</div><div class="tt-row tt-tokens">当天无调用</div></div>`;
  }
  let html = `<div class="tt"><div class="tt-date">${d.date}</div>`;
  if (!d.models.length) {
    html += `<div class="tt-row tt-tokens">当天无调用</div>`;
  }
  for (const m of d.models) {
    const color = MODEL_COLOR(m.model);
    html +=
      `<div class="tt-row"><span class="tt-model" style="color:${color}">${m.model}</span><br>` +
      `<span class="tt-tokens">命中 ${fmtTokens(m.hit)} · 新输入 ${fmtTokens(m.miss)} · 输出 ${fmtTokens(m.output)}` +
      ` · 命中率 <b>${m.hitRate}</b></span></div>`;
  }
  const mult = d.old > 0 ? `${fmtMult(d.off / d.old)} ~ ${fmtMult(d.peak / d.old)}` : "—";
  html +=
    `<div class="tt-cost">原价 <b>${sym()}${fmtMoney(d.old)}</b>` +
    ` &nbsp;·&nbsp; 低谷 <b style="color:${LINE_COLOR("off")}">${sym()}${fmtMoney(d.off)}</b>` +
    ` &nbsp;·&nbsp; 高峰 <b style="color:${LINE_COLOR("peak")}">${sym()}${fmtMoney(d.peak)}</b><br>` +
    `涨幅（低谷~高峰）：<b>${mult}</b></div></div>`;
  return html;
}

function initChart() {
  if (typeof window.echarts === "undefined" || !$("chart")) {
    $("chart").innerHTML = '<div id="chartFallback">图表库加载失败（web/echarts.min.js 缺失），请重新构建页面。</div>';
    return;
  }
  chart = window.echarts.init($("chart"));
  chart.setOption(buildOption());
  chart.on("datazoom", renderSummary);
  window.addEventListener("resize", () => chart && chart.resize());
}

/* ---------- 交互 ---------- */
function applyPreset(name) {
  const last = DATES[DATES.length - 1];
  const first = DATES[0];
  const monthBound = (ym) => {
    const ds = DATES.filter((d) => d.startsWith(ym));
    return ds.length ? [ds[0], ds[ds.length - 1]] : null;
  };
  const shift = (n) => {
    const idx = Math.max(0, DATES.length - n);
    return [DATES[idx], last];
  };
  const presets = {
    all: [first, last],
    jun: monthBound("2026-06"),
    jul: monthBound("2026-07"),
    aug: monthBound("2026-08"),
    last7: shift(7),
    last14: shift(14),
  };
  const r = presets[name];
  if (!r) return;
  state.window = r;
  if (chart) {
    try { chart.dispatchAction({ type: "dataZoom", startValue: r[0], endValue: r[1] }); } catch (err) { /* 忽略 */ }
  }
  renderSummary();
}

function markPreset() {
  const [s, e] = state.window;
  document.querySelectorAll("#presets button").forEach((b) => {
    const r = resolvePreset(b.dataset.preset);
    b.classList.toggle("active", !!r && r[0] === s && r[1] === e);
  });
}
function resolvePreset(name) {
  const last = DATES[DATES.length - 1];
  const first = DATES[0];
  const monthBound = (ym) => {
    const ds = DATES.filter((d) => d.startsWith(ym));
    return ds.length ? [ds[0], ds[ds.length - 1]] : null;
  };
  const shift = (n) => [DATES[Math.max(0, DATES.length - n)], last];
  const presets = {
    all: [first, last], jun: monthBound("2026-06"), jul: monthBound("2026-07"),
    aug: monthBound("2026-08"), last7: shift(7), last14: shift(14),
  };
  return presets[name] || null;
}

/* ---------- 换肤系统 ---------- */
function updateSwatches() {
  const sw = { old: $("swOld"), off: $("swOff"), peak: $("swPeak") };
  if (sw.old) sw.old.style.background = LINE_COLOR("old");
  if (sw.off) sw.off.style.background = LINE_COLOR("off");
  if (sw.peak) sw.peak.style.background = LINE_COLOR("peak");
}
function applyTheme(id) {
  if (!THEMES[id]) id = "neo";
  currentTheme = id;
  document.body.dataset.theme = id;
  try { localStorage.setItem("ds_theme", id); } catch (err) { /* 忽略 */ }
  const badgeText = $("badgeText");
  if (badgeText) badgeText.textContent = BADGE_TEXT[id] || "";
  const win = state.window;
  if (chart) {
    chart.setOption(buildOption(), { notMerge: true });
    try { chart.dispatchAction({ type: "dataZoom", startValue: win[0], endValue: win[1] }); } catch (err) { /* 忽略 */ }
  }
  updateSwatches();
  renderSummary();
  renderThemePicker();
}
function renderThemePicker() {
  const grid = $("themeGrid");
  if (!grid) return;
  grid.innerHTML = "";
  for (const [id, t] of Object.entries(THEMES)) {
    const card = document.createElement("div");
    card.className = "theme-card" + (id === currentTheme ? " active" : "");
    card.dataset.theme = id;
    card.innerHTML =
      `<div class="theme-preview t-${id}">` +
      `<span class="tp-bar" style="background:${t.chart.lines.peak};width:34%"></span>` +
      `<span class="tp-bar" style="background:${t.chart.lines.off};width:54%"></span>` +
      `<span class="tp-bar" style="background:${t.chart.lines.old};width:42%"></span>` +
      `<span class="tp-blocks"><i></i><i></i></span>` +
      `</div>` +
      `<div class="theme-name">${t.name}</div>` +
      `<div class="theme-desc">${t.desc}</div>` +
      `<span class="theme-tag">${id === currentTheme ? "✓ 使用中" : ""}</span>`;
    card.addEventListener("click", () => { applyTheme(id); closeThemeModal(); });
    grid.appendChild(card);
  }
}
function openThemeModal() {
  renderThemePicker();
  $("themeModal").hidden = false;
}
function closeThemeModal() {
  $("themeModal").hidden = true;
}

/* ---------- 启动 ---------- */
const meta = DATA.meta;
$("metaLine").textContent =
  `价格抓取日期 ${meta.fetched_at} · 新价格 2026-08-17 00:00（北京时间）起生效 · ` +
  `高峰时段 ${meta.peak_hours_beijing.join("、")}（低谷价 = 高峰价 × 1/2）· 页面生成 ${DATA.built_at}`;

$("presets").addEventListener("click", (e) => {
  const btn = e.target.closest("button");
  if (btn) applyPreset(btn.dataset.preset);
});
$("modeToggle").addEventListener("click", (e) => {
  const btn = e.target.closest("button");
  if (btn) setMode(btn.dataset.mode);
});
$("themeBtn").addEventListener("click", openThemeModal);
$("modalClose").addEventListener("click", closeThemeModal);
$("themeModal").addEventListener("click", (e) => {
  if (e.target && e.target.id === "themeModal") closeThemeModal();
});
document.addEventListener("keydown", (e) => {
  if (e && e.key === "Escape") closeThemeModal();
});

rebuildDaily();
initChart();
initModelToggle();
renderSummary();
updateSwatches();
markModeButtons();
markModelButtons();

/* ---------- 供冒烟测试使用 ---------- */
if (typeof globalThis !== "undefined") {
  globalThis.__T = {
    state, DAILY: () => DAILY, rebuildDaily, computeSummary, currentDays,
    renderSummary, tooltipFor, applyPreset, applyTheme, openThemeModal, closeThemeModal,
    renderThemePicker, THEMES, getTheme: () => currentTheme, getChart: () => chart, buildOption,
    setMode, setModel, markModelButtons, initModelToggle,
    PRICED_MODELS, MODEL_LABEL, modelLabel, DATA_DAYS, ALL_DATES, DATA,
  };
  /* DATES 随模式切换变化，暴露为活引用而非快照 */
  Object.defineProperty(globalThis.__T, "DATES", { get: () => DATES });
}
