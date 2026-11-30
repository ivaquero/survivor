/**
 * 本机状态。只存「条件」与「自选」，不存任何算出来的数字——
 * 数字每次都由后端重算，避免本地缓存与数据源不一致。
 *
 * 月份、天气、地点默认不落在这里：它们由定位结果推出来（见 main.js 的
 * `priceInputs()`），用户手动改过才写 `locationOverride` / `weatherOverride`。
 */

// v4：判定口径改了——一餐钠上限是日额度的 45%、每道菜记 0.5 g 盐。
// 老状态里存着 sodiumMaxPerDish=800，对新数据（每道 200 mg）等于没有约束，
// 直接换 key 让旧值失效，比写迁移更不容易出错。
const KEY = "meal-planner/v4";

const DEFAULTS = {
  tab: "today",
  // 组一餐
  proteinMin: 40,
  sodiumMaxPerDish: 300,
  minutes: 25,
  kcal: "",
  allowSemi: false,
  have: [],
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
