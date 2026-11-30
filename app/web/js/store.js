/**
 * 本机状态。只存「条件」与「自选」，不存任何算出来的数字——
 * 数字每次都由后端重算，避免本地缓存与数据源不一致。
 */

const KEY = "meal-planner/v1";

const DEFAULTS = {
  tab: "today",
  // 组一餐
  proteinMin: 40,
  sodiumMaxPerDish: 800,
  minutes: 25,
  kcal: "",
  allowSemi: false,
  have: [],
  // 采购
  month: new Date().getMonth() + 1,
  weather: "none",
  location: "tier1",
  channel: "auto",
  week: 1,
  shopMode: "week",
  dishes: [],
  // 参考
  refItem: "leafy-greens",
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

export function reset() {
  Object.assign(state, DEFAULTS, { month: new Date().getMonth() + 1 });
  save();
}
