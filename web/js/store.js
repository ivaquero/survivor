/**
 * 本机状态。只存「条件」与「自选」，不存任何算出来的数字——
 * 数字每次都由后端重算，避免本地缓存与数据源不一致。
 *
 * 月份、天气、地点默认不落在这里：它们由定位结果推出来（见 main.js 的
 * `priceInputs()`），用户手动改过才写 `locationOverride` / `weatherOverride`。
 */

// v7：加了一周的记录。v6 的 todayMeals 结构没变，但周账靠 weekLog，
// 旧状态里没有这个字段；沿用旧 key 会让「这一周」从零开始还混着昨天的今天。
// 换 key 让旧值失效，比写迁移更不容易出错。
const KEY = "survivor/v7";

const pad2 = (n) => String(n).padStart(2, "0");

// 本地日期，不用 toISOString()：那是 UTC，晚上十点以后会跳到第二天。
export function todayKey(d = new Date()) {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

function lastSevenDays(log) {
  const keep = new Set();
  for (let i = 0; i < 7; i++) {
    const d = new Date();
    d.setDate(d.getDate() - i);
    keep.add(todayKey(d));
  }
  return Object.fromEntries(Object.entries(log || {}).filter(([k]) => keep.has(k)));
}

const DEFAULTS = {
  tab: "today",
  // 组一餐
  proteinMin: 30,
  minutes: 25,
  kcal: "",
  allowSemi: false,
  have: [],
  // 今天已经吃过的那几餐，每项是菜 id 的数组。只存 id，营养每次由后端重算。
  // 它是 weekLog[今天] 的镜像：记账时两处一起写，跨天由 load() 从 weekLog 恢复。
  todayMeals: [],
  // 最近七天的餐：日期 → 当天的餐（每项是菜 id 数组）。后端算周额度用。
  weekLog: {},
  // 采购
  channel: "xianfeng", // 超市；"auto" = 按品项分工，三家混买
  shopMode: "baseline", // baseline = 每周固定周转，dishes = 另加自选菜
  dishes: [],
  locationOverride: "", // 空 = 跟着定位走
  weatherOverride: "", // 空 = 跟着天气走
};

export const state = { ...DEFAULTS };

export function load() {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    for (const k of Object.keys(DEFAULTS)) {
      if (saved[k] !== undefined) state[k] = saved[k];
    }
  } catch {
    /* 存储不可用（隐私模式）时按默认值走，不阻断使用 */
  }
  // 跨天翻页：今天从周账里取，昨天及更早留在 weekLog 里给周额度看。
  state.weekLog = lastSevenDays(state.weekLog);
  state.todayMeals = state.weekLog[todayKey()] || [];
}

export function save() {
  try {
    const out = {};
    for (const k of Object.keys(DEFAULTS)) out[k] = state[k];
    localStorage.setItem(KEY, JSON.stringify(out));
  } catch {
    /* 配额满了就放弃持久化，功能不受影响 */
  }
}

export function patch(next) {
  Object.assign(state, next);
  save();
}

/** 记下这一餐：今天与周账一起写，避免两处不同步。 */
export function logMeal(ids) {
  const k = todayKey();
  const day = [...(state.weekLog[k] || []), ids].slice(0, 2);
  patch({ todayMeals: day, weekLog: { ...state.weekLog, [k]: day } });
}

/** 只清今天，不动前几天——周额度不因为按错一次按钮就归零。 */
export function clearDay() {
  const next = { ...state.weekLog };
  delete next[todayKey()];
  patch({ todayMeals: [], weekLog: next });
}
