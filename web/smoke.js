// 冒烟测试：无头验证单折线图版 app.js 的应用逻辑（用模拟 echarts，浏览器中渲染使用真实 ECharts）
"use strict";
const fs = require("fs");
const path = require("path");

// 最小 DOM 桩
function makeEl(id) {
  const el = {
    id: id || "anon",
    children: [],
    style: {},
    _t: "",
    _h: "",
    dataset: {},
    setAttribute() {},
    appendChild(c) { this.children.push(c); },
    addEventListener() {},
    classList: { toggle() {}, add() {}, remove() {} },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
    get innerHTML() { return this._h; },
    set innerHTML(v) { this._h = String(v); this.children.length = 0; },
    get textContent() { return this._t; },
    set textContent(v) { this._t = String(v); },
  };
  return el;
}
const els = new Map();
global.document = {
  getElementById(id) {
    if (!els.has(id)) els.set(id, makeEl(id));
    return els.get(id);
  },
  createElementNS(ns, tag) { return makeEl(tag); },
  createElement(tag) { return makeEl(tag); },
  querySelectorAll() { return []; },
  addEventListener() {},
  body: makeEl("body"),
};
global.localStorage = {
  _s: {},
  getItem(k) { return Object.prototype.hasOwnProperty.call(this._s, k) ? this._s[k] : null; },
  setItem(k, v) { this._s[k] = String(v); },
};

// 模拟 echarts：记录 option；dataZoom 动作同时更新滑窗的百分比（start/end）与日期值
function makeFakeChart() {
  const chart = {
    _option: null,
    setOption(o) { this._option = JSON.parse(JSON.stringify(o)); },
    getOption() { return this._option || {}; },
    on() {},
    resize() {},
    dispatchAction(a) {
      if (a.type === "dataZoom" && a.startValue != null) {
        const slider = ((this._option && this._option.dataZoom) || []).find((z) => z.type === "slider");
        if (slider && globalThis.__T) {
          const dates = __T.DATES;
          let i0 = dates.indexOf(a.startValue);
          let i1 = dates.indexOf(a.endValue);
          if (i0 < 0) i0 = 0;
          if (i1 < 0) i1 = dates.length - 1;
          slider.start = dates.length > 1 ? (i0 / (dates.length - 1)) * 100 : 0;
          slider.end = dates.length > 1 ? (i1 / (dates.length - 1)) * 100 : 100;
          slider.startValue = a.startValue;
          slider.endValue = a.endValue;
        }
      }
    },
    renderToSVGString() { return "<svg>mock</svg>"; },
  };
  return chart;
}
const fakeChart = makeFakeChart();
global.window = { addEventListener() {}, echarts: { init: () => fakeChart } };

// 注入嵌入数据并执行 app.js
const html = fs.readFileSync(path.join(__dirname, "..", "calculator.html"), "utf8");
const m = html.match(/<script type="application\/json" id="appData">([\s\S]*?)<\/script>/);
if (!m) throw new Error("calculator.html 中未找到 appData");
global.document.getElementById("appData").textContent = m[1];

const src = fs.readFileSync(path.join(__dirname, "app.js"), "utf8");
eval(src);

const assert = (cond, msg) => {
  if (!cond) { console.error("FAIL: " + msg); process.exitCode = 1; }
  else console.log("ok: " + msg);
};
const text = (id) => els.get(id).textContent;
const num = (s) => parseFloat(String(s).replace(/[^\d.]/g, ""));
const near = (a, b, tol) => Math.abs(a - b) <= tol;

/* 独立重算期望值：直接从页面嵌入数据出发（不依赖 app.js 的计算实现），数据更新后测试无需改数字 */
const DATA = __T.DATA;
function expectedSums(dates, modelFilter) {
  const s = { old: 0, off: 0, peak: 0, hit: 0, miss: 0, output: 0 };
  for (const date of dates) {
    const pm = DATA.daily[date];
    if (!pm) continue;
    for (const model of Object.keys(pm)) {
      if (modelFilter && modelFilter !== "all" && model !== modelFilter) continue;
      const p = DATA.prices[model];
      if (!p) continue;
      const d = pm[model];
      const c = (k) => (d.hit * p.hit[k] + d.miss * p.miss[k] + d.output * p.output[k]) / 1e6;
      s.old += c("old"); s.off += c("off"); s.peak += c("peak");
      s.hit += d.hit; s.miss += d.miss; s.output += d.output;
    }
  }
  return s;
}
const mult = (a, b) => (a / b).toFixed(2) + "×";
const hrOf = (s) => (s.hit / (s.hit + s.miss) * 100).toFixed(1) + "%";
const labelOf = (dates) => `${dates[0]} ~ ${dates[dates.length - 1]} · ${dates.length} 天`;

const N = __T.ALL_DATES.length;   // 逐天模式横轴天数（日历日连续）
const M = __T.DATA_DAYS.length;   // 有数据的天数
const EMPTY = N - M;              // 空白天数
const expAll = expectedSums(__T.ALL_DATES);

// 全范围汇总（人民币，默认逐天模式）
assert(near(num(text("sumOld")), expAll.old, 0.01), `全范围原价 = ${text("sumOld")}（期望 ${expAll.old.toFixed(2)}）`);
assert(near(num(text("sumOff")), expAll.off, 0.01), `全范围低谷 = ${text("sumOff")}（期望 ${expAll.off.toFixed(2)}）`);
assert(near(num(text("sumPeak")), expAll.peak, 0.01), `全范围高峰 = ${text("sumPeak")}（期望 ${expAll.peak.toFixed(2)}）`);
assert(text("sumMult") === `${mult(expAll.off, expAll.old)} ~ ${mult(expAll.peak, expAll.old)}`,
  `全范围涨幅区间 = ${text("sumMult")}`);
assert(text("subLine").includes(hrOf(expAll)), `命中率 = ${text("subLine")}`);
assert(text("rangeLabel") === labelOf(__T.ALL_DATES), `范围标签 = ${text("rangeLabel")}`);
assert(__T.currentDays().length === N, `currentDays 全范围 ${N} 天（实际 ${__T.currentDays().length}）`);
assert(!text("sumOld").includes("$"), "计价符号为人民币 ¥");

// 图表 option 结构（逐天模式：空白天折线值 0 + scatter 圆点标记）
const opt = __T.buildOption();
assert(opt.series.length === 4, `四条系列（3 折线 + 0 点位 scatter，实际 ${opt.series.length}）`);
assert(opt.series.every((s) => s.data.length === N), `每条系列 ${N} 个数据点`);
assert(opt.series[0].data.every((v) => v !== null), "逐天模式折线无 null（空白天为 0）");
assert(opt.series[0].data.filter((v) => v === 0).length === EMPTY,
  `逐天模式空白天折线值 0 共 ${EMPTY} 个（实际 ${opt.series[0].data.filter((v) => v === 0).length}）`);
const scatter = opt.series[3];
assert(scatter.data.filter((v) => v !== null).length === EMPTY,
  `scatter 0 点位 ${EMPTY} 个（实际 ${scatter.data.filter((v) => v !== null).length}）`);
const emptyDate = __T.ALL_DATES.find((d) => !__T.DATA_DAYS.includes(d));
const idxEmptyDay = __T.DAILY().findIndex((d) => d.date === emptyDate);
assert(JSON.stringify(scatter.data[idxEmptyDay]) === JSON.stringify([emptyDate, 0]),
  `空白天 ${emptyDate} scatter 点位为 [日期, 0]`);
assert(opt.legend.data.length === 3, "图例只含三条折线");
assert(opt.xAxis.data.length === N && opt.xAxis.data[0] === __T.ALL_DATES[0], "X 轴日期正确");
assert(opt.yAxis.min === 0, "逐天模式 Y 轴从 0 起");
assert(opt.dataZoom.some((z) => z.type === "slider"), "包含滑窗 dataZoom");

// 工具提示内容（最后一个有数据的天 + 第一个空白天）
const lastDataDate = __T.DATA_DAYS[__T.DATA_DAYS.length - 1];
const idxLast = __T.DAILY().findIndex((d) => d.date === lastDataDate);
assert(idxLast >= 0, `找到 ${lastDataDate} 数据点`);
const tt = __T.tooltipFor(idxLast);
assert(tt.includes(lastDataDate), "提示框含日期");
assert(tt.includes("deepseek-v4-flash") || tt.includes("deepseek-v4-pro"), "提示框含模型名");
assert(tt.includes("命中率"), "提示框含命中率");
assert(tt.includes("原价") && tt.includes("低谷") && tt.includes("高峰"), "提示框含三种计费");
const ttEmpty = __T.tooltipFor(idxEmptyDay);
assert(ttEmpty.includes("当天无调用"), `空白天 ${emptyDate} 提示框显示「当天无调用」`);

// 预设范围（逐天模式：按连续日历日换算）
const augDates = __T.ALL_DATES.filter((d) => d.startsWith("2026-08"));
const junDates = __T.ALL_DATES.filter((d) => d.startsWith("2026-06"));
__T.applyPreset("aug");
assert(text("rangeLabel") === labelOf(augDates), `8月预设范围 = ${text("rangeLabel")}`);
assert(__T.currentDays().length === augDates.length, `currentDays 8月 ${augDates.length} 天（实际 ${__T.currentDays().length}）`);
assert(near(num(text("sumOld")), expectedSums(augDates).old, 0.01), `8月原价 = ${text("sumOld")}`);
__T.applyPreset("jun");
assert(near(num(text("sumOld")), expectedSums(junDates).old, 0.01), `6月原价 = ${text("sumOld")}`);
__T.applyPreset("last7");
assert(text("rangeLabel").includes("7 天"), `近7天范围 = ${text("rangeLabel")}`);
assert(__T.currentDays().length === 7, `currentDays 近7天 7 天（实际 ${__T.currentDays().length}）`);
__T.applyPreset("all");
assert(text("rangeLabel") === labelOf(__T.ALL_DATES), `回到全部 = ${text("rangeLabel")}`);

// ── 横轴模式切换：有数据天 / 逐天 ──
__T.setMode("data");
assert(__T.state.mode === "data" && __T.DATES.length === M, `有数据天模式 = ${M} 天（实际 ${__T.DATES.length}）`);
assert(global.localStorage.getItem("ds_mode") === "data", "模式已写入 localStorage");
assert(__T.buildOption().series[0].data.every((v) => v !== null), "有数据天模式无 null 点");
assert(__T.buildOption().series[3].data.every((v) => v === null), "有数据天模式无 0 点位 scatter");
assert(__T.buildOption().xAxis.data.length === M, `有数据天 X 轴 ${M} 天（实际 ${__T.buildOption().xAxis.data.length}）`);
assert(__T.currentDays().length === M, `currentDays 有数据天 ${M} 天（实际 ${__T.currentDays().length}）`);
assert(near(num(text("sumOld")), expAll.old, 0.01), "有数据天合计不变 = " + text("sumOld"));
const augDataDates = __T.DATA_DAYS.filter((d) => d.startsWith("2026-08"));
__T.applyPreset("aug");
assert(text("rangeLabel") === labelOf(augDataDates), `有数据天 8月范围 = ${text("rangeLabel")}`);
assert(__T.currentDays().length === augDataDates.length, `有数据天 8月 ${augDataDates.length} 天（实际 ${__T.currentDays().length}）`);
__T.setMode("daily");
assert(__T.state.mode === "daily" && __T.DATES.length === N, `切回逐天模式 ${N} 天`);
__T.applyPreset("all");
assert(__T.currentDays().length === N, `逐天模式回到全部 ${N} 天`);

// ── 模型筛选：全部（合并）/ Flash（单独）/ Pro（单独） ──
assert(__T.state.model === "all", `初始模型筛选 = ${__T.state.model}`);
const mtBtns = els.get("modelToggle").children;
assert(mtBtns.length === 1 + __T.PRICED_MODELS.length,
  `模型筛选按钮 ${1 + __T.PRICED_MODELS.length} 个（实际 ${mtBtns.length}）`);
assert(mtBtns[0].textContent === "全部", "模型筛选首按钮为「全部」");
assert(mtBtns.slice(1).some((b) => b.textContent === "Flash"), "模型筛选含「Flash」按钮");
assert(mtBtns.slice(1).some((b) => b.textContent === "Pro"), "模型筛选含「Pro」按钮");

__T.setModel("deepseek-v4-flash");
assert(__T.state.model === "deepseek-v4-flash", `筛选后模型 = ${__T.state.model}`);
assert(global.localStorage.getItem("ds_model") === "deepseek-v4-flash", "模型筛选已写入 localStorage");
assert(near(num(text("sumOld")), expectedSums(__T.ALL_DATES, "deepseek-v4-flash").old, 0.01),
  `Flash 单独原价 = ${text("sumOld")}（期望 ${expectedSums(__T.ALL_DATES, "deepseek-v4-flash").old.toFixed(2)}）`);
assert(near(num(text("sumPeak")), expectedSums(__T.ALL_DATES, "deepseek-v4-flash").peak, 0.01),
  `Flash 单独高峰 = ${text("sumPeak")}`);
const ttFlash = __T.tooltipFor(idxLast);
assert(!ttFlash.includes("deepseek-v4-pro"), "Flash 筛选后提示框不含 pro 模型");

__T.setModel("deepseek-v4-pro");
assert(__T.state.model === "deepseek-v4-pro", `筛选后模型 = ${__T.state.model}`);
assert(near(num(text("sumOff")), expectedSums(__T.ALL_DATES, "deepseek-v4-pro").off, 0.01),
  `Pro 单独低谷 = ${text("sumOff")}`);
assert(near(num(text("sumOld")), expectedSums(__T.ALL_DATES, "deepseek-v4-pro").old, 0.01),
  `Pro 单独原价 = ${text("sumOld")}`);

__T.setModel("all");
assert(__T.state.model === "all", "恢复合并计算 = all");
assert(global.localStorage.getItem("ds_model") === "all", "模型筛选恢复已写入 localStorage");
assert(near(num(text("sumOld")), expAll.old, 0.01), `恢复全部后原价 = ${text("sumOld")}（期望 ${expAll.old.toFixed(2)}）`);
assert(near(num(text("sumOff")), expAll.off, 0.01), `恢复全部后低谷 = ${text("sumOff")}`);
assert(near(num(text("sumPeak")), expAll.peak, 0.01), `恢复全部后高峰 = ${text("sumPeak")}`);

// ── 换肤系统 ──
assert(__T.getTheme() === "neo", `初始主题 = ${__T.getTheme()}`);
assert(document.body.dataset.theme === "neo", "body 数据集主题为 neo");

__T.openThemeModal();
assert(els.get("themeModal").hidden === false, "换肤弹窗已打开");
assert(els.get("themeGrid").children.length === 6, `主题卡片数量 = ${els.get("themeGrid").children.length}`);
assert(els.get("themeGrid").children[1].innerHTML.includes("极光玻璃"), "弹窗含「极光玻璃」主题卡片");
assert(els.get("themeGrid").children[0].innerHTML.includes("柔光拟态"), "弹窗含「柔光拟态」主题卡片");
assert(els.get("themeGrid").children[2].innerHTML.includes("墨韵宣纸"), "弹窗含「墨韵宣纸」主题卡片");
assert(els.get("themeGrid").children[3].innerHTML.includes("深空终端"), "弹窗含「深空终端」主题卡片");
assert(els.get("themeGrid").children[4].innerHTML.includes("青绿山水"), "弹窗含「青绿山水」主题卡片");
  assert(els.get("themeGrid").children[5].innerHTML.includes("雾霭冰蓝"), "弹窗含「雾霭冰蓝」主题卡片");

__T.applyTheme("aurora");
assert(__T.getTheme() === "aurora", `切换后主题 = ${__T.getTheme()}`);
assert(document.body.dataset.theme === "aurora", "body 数据集主题为 aurora");
assert(global.localStorage.getItem("ds_theme") === "aurora", "主题已写入 localStorage");
assert(__T.buildOption().series[2].lineStyle.color === "#fb7185", "aurora 高峰线颜色 = #fb7185");
assert(__T.buildOption().series[0].lineStyle.color === "#8fa3c8", "aurora 原价线颜色 = #8fa3c8");
assert(__T.buildOption().tooltip.backgroundColor === "rgba(15,20,38,0.92)", "aurora 提示框为深色玻璃");
assert(els.get("themeGrid").children[1].innerHTML.includes("使用中"), "弹窗标记当前主题为极光玻璃");

__T.applyTheme("neo");
assert(__T.getTheme() === "neo", "切回默认主题 neo");
assert(__T.buildOption().series[2].lineStyle.color === "#ef7d90", "neo 高峰线颜色 = #ef7d90");
assert(els.get("badgeText").textContent === "2026-08-17 起 · 峰谷计价", "neo 徽章文案恢复");

// ── 主题三 · 墨韵宣纸 ──
__T.applyTheme("paper");
assert(__T.getTheme() === "paper", `第三主题 = ${__T.getTheme()}`);
assert(document.body.dataset.theme === "paper", "body 数据集主题为 paper");
assert(global.localStorage.getItem("ds_theme") === "paper", "paper 主题已写入 localStorage");
assert(__T.buildOption().series[2].lineStyle.color === "#b3402a", "paper 高峰线颜色 = #b3402a（朱砂）");
assert(__T.buildOption().series[1].lineStyle.color === "#4a6b57", "paper 低谷线颜色 = #4a6b57（黛绿）");
assert(__T.buildOption().tooltip.backgroundColor === "#fdfaf1", "paper 提示框为宣纸色");
assert(els.get("badgeText").textContent === "8·17 生效", "paper 徽章变为朱砂印文案");
assert(els.get("themeGrid").children[2].innerHTML.includes("使用中"), "弹窗标记当前主题为墨韵宣纸");

// ── 主题四 · 深空终端（科幻） ──
__T.applyTheme("scifi");
assert(__T.getTheme() === "scifi", `第四主题 = ${__T.getTheme()}`);
assert(document.body.dataset.theme === "scifi", "body 数据集主题为 scifi");
assert(global.localStorage.getItem("ds_theme") === "scifi", "scifi 主题已写入 localStorage");
assert(__T.buildOption().series[2].lineStyle.color === "#ffb84d", "scifi 高峰线颜色 = #ffb84d（琥珀警示）");
assert(__T.buildOption().series[1].lineStyle.color === "#2ee6a8", "scifi 低谷线颜色 = #2ee6a8（霓虹绿）");
assert(__T.buildOption().tooltip.backgroundColor === "rgba(6,10,20,0.95)", "scifi 提示框为 HUD 深色");
assert(els.get("badgeText").textContent === "8·17 起 · 峰谷价在线", "scifi 徽章文案");
assert(els.get("themeGrid").children[3].innerHTML.includes("使用中"), "弹窗标记当前主题为深空终端");

// ── 主题五 · 青绿山水 ──
__T.applyTheme("qinglv");
assert(__T.getTheme() === "qinglv", `第五主题 = ${__T.getTheme()}`);
assert(document.body.dataset.theme === "qinglv", "body 数据集主题为 qinglv");
assert(global.localStorage.getItem("ds_theme") === "qinglv", "qinglv 主题已写入 localStorage");
assert(__T.buildOption().series[2].lineStyle.color === "#c0452e", "qinglv 高峰线颜色 = #c0452e（朱砂）");
assert(__T.buildOption().series[1].lineStyle.color === "#4f9d7d", "qinglv 低谷线颜色 = #4f9d7d（石绿）");
assert(__T.buildOption().tooltip.backgroundColor === "rgba(251,247,236,0.96)", "qinglv 提示框为绢本色");
assert(els.get("badgeText").textContent === "8·17 调价", "qinglv 徽章为朱砂印文案");
  assert(els.get("themeGrid").children[4].innerHTML.includes("使用中"), "弹窗标记当前主题为青绿山水");


  // ── 主题六 · 雾霭冰蓝 ──
  __T.applyTheme("mist");
  assert(__T.getTheme() === "mist", `第六主题 = ${__T.getTheme()}`);
  assert(document.body.dataset.theme === "mist", "body 数据集主题为 mist");
  assert(global.localStorage.getItem("ds_theme") === "mist", "mist 主题已写入 localStorage");
  assert(__T.buildOption().series[2].lineStyle.color === "#cf7a72", "mist 高峰线颜色 = #cf7a72（雾玫）");
  assert(__T.buildOption().series[1].lineStyle.color === "#3f8f8f", "mist 低谷线颜色 = #3f8f8f（雾青）");
  assert(__T.buildOption().tooltip.backgroundColor === "rgba(250,252,254,0.94)", "mist 提示框为冷雾磨砂");
  assert(els.get("badgeText").textContent === "8·17 起 · 新价生效", "mist 徽章文案");
  assert(els.get("themeGrid").children[5].innerHTML.includes("使用中"), "弹窗标记当前主题为雾霭冰蓝");

__T.applyTheme("neo");

__T.closeThemeModal();
assert(els.get("themeModal").hidden === true, "换肤弹窗已关闭");
assert(near(num(text("sumOld")), expAll.old, 0.01), "切肤后汇总数据不变 = " + text("sumOld"));

console.log(process.exitCode ? "\n存在失败项" : "\n全部通过 ✔");
