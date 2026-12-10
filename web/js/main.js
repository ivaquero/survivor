import { api } from "./api.js";
import { coords } from "./coords.js";
import { load as loadState, patch, state } from "./store.js";
import { esc, skeleton } from "./ui.js";
import * as today from "./views/today.js";
import * as shop from "./views/shop.js";
import * as refs from "./views/refs.js";

const VIEWS = { today, shop, refs };
// 顺序即数据源的书写顺序：VIEWS 里的键就是标签页顺序
const ORDER = Object.keys(VIEWS);
const NUM_BINDS = new Set(["proteinMin", "minutes"]);

const ctx = {
  state,
  catalog: null,
  recipeMap: {},
  local: null, // 定位结果；null 且没报错 = 还在查
  localError: "",
  data: { today: null, shop: null, refs: null },
  busy: { today: false, shop: false, refs: false, local: false },
  render,
  go,
  compose,
  loadShop,
  retryLocal,
};

/* ---------------------------------------------------------------- 渲染 */
function render() {
  const view = VIEWS[state.tab] || today;
  const root = document.getElementById("view");
  root.innerHTML = view.template(ctx);
  for (const t of document.querySelectorAll(".tab")) {
    t.setAttribute("aria-selected", String(t.dataset.tab === state.tab));
    t.tabIndex = t.dataset.tab === state.tab ? 0 : -1;
  }
}

function go(tab) {
  if (!VIEWS[tab]) return;
  patch({ tab });
  render();
  window.scrollTo({ top: 0, behavior: "smooth" });
  if (tab === "today" && !ctx.data.today && !ctx.busy.today) compose();
  if (tab === "shop") loadShop();
  if (tab === "refs" && !ctx.data.refs && !ctx.busy.refs) loadRefs();
}

/* ---------------------------------------------------------------- 定位 */
/**
 * 报价要的三个维度（月份、天气、地点）全部来自定位；用户手动改过就用改的。
 * 定位还没回来时按「本月、未报天气、一线基准价」先算，回来后自动重算一次。
 */
function priceInputs() {
  const L = ctx.local;
  return {
    month: L?.month ?? new Date().getMonth() + 1,
    weather: state.weatherOverride || (L && L.kind !== "none" ? L.kind : ""),
    location: state.locationOverride || L?.location || "tier1",
  };
}

async function locate(force = false) {
  if (ctx.busy.local) return;
  ctx.busy.local = true;
  ctx.localError = "";
  render();
  try {
    const c = await coords(force);
    if (!c) {
      ctx.localError = "浏览器没给坐标：定位授权被拒，IP 定位也没连上";
    } else {
      ctx.local = await api.place({ lat: c.lat, lon: c.lon, refresh: force ? 1 : "" });
      ctx.local.source = c.source;
    }
  } catch (e) {
    // 一次刷新失败不要打回默认值：保留上一次的定位结果，只在旁边报错
    ctx.localError = e.message;
  } finally {
    ctx.busy.local = false;
    render();
    if (state.tab === "shop") loadShop();
  }
}

function retryLocal() {
  locate(true);
}

/* ---------------------------------------------------------------- 数据 */
async function compose() {
  if (ctx.busy.today) return;
  ctx.busy.today = true;
  render();
  try {
    ctx.data.today = await api.compose({
      kcal: state.kcal === "" ? null : state.kcal,
      proteinMin: state.proteinMin,
      minutes: state.minutes,
      have: state.have,
      allowSemi: state.allowSemi,
      // 今天与最近七天已经吃过的餐。只传菜 id，营养由后端重算——账不能由客户端决定。
      dayMeals: state.todayMeals,
      weekMeals: state.weekLog,
    });
  } catch (e) {
    ctx.data.today = { ok: false, reason: e.message };
  } finally {
    ctx.busy.today = false;
    render();
  }
}

let shopTimer = null;
function scheduleShop() {
  clearTimeout(shopTimer);
  shopTimer = setTimeout(loadShop, 260);
}

const settled = (r) => (r.status === "fulfilled" ? r.value : null);

async function loadShop() {
  ctx.busy.shop = true;
  render();

  const body = { ...priceInputs(), channel: state.channel, baseline: true };
  if (state.shopMode === "dishes" && state.dishes.length) body.dishes = state.dishes;

  const [b, sw, sp, fr] = await Promise.allSettled([
    api.basket(body),
    api.shelfWeek(body),
    api.shelfSplit(body),
    api.fruit({ month: body.month }),
  ]);

  const firstErr = [b, sw, sp, fr].find((r) => r.status === "rejected");

  ctx.data.shop = {
    inputs: body,
    basket: settled(b),
    shelf: settled(sw),
    split: settled(sp),
    fruit: settled(fr),
    error: firstErr ? firstErr.reason.message : "",
  };
  ctx.busy.shop = false;
  render();
}

async function loadRefs() {
  if (ctx.busy.refs) return;
  ctx.busy.refs = true;
  render();
  try {
    ctx.data.refs = await api.reference();
  } catch (e) {
    ctx.data.refs = null;
    console.error(e);
  } finally {
    ctx.busy.refs = false;
    render();
  }
}

/* ---------------------------------------------------------------- 事件 */
function applyBind(el) {
  const key = el.dataset.bind;
  let value;
  if (el.type === "checkbox") value = el.checked;
  else if (el.type === "number" || el.type === "range")
    value = el.value === "" ? "" : Number(el.value);
  else if (NUM_BINDS.has(key)) value = Number(el.value);
  else value = el.value;

  patch({ [key]: value });

  const label = document.getElementById(`val-${key}`);
  if (label) label.textContent = key === "minutes" ? `${value} 分` : `${value} g`;
}

document.addEventListener("click", (e) => {
  const tab = e.target.closest(".tab");
  if (tab) {
    go(tab.dataset.tab);
    return;
  }
  const act = e.target.closest("[data-act]");
  if (!act) return;
  VIEWS[state.tab]?.onAction?.(act.dataset.act, act, ctx);
});

document.addEventListener("input", (e) => {
  const el = e.target;
  if (el.dataset?.bind) applyBind(el);
  VIEWS[state.tab]?.onInput?.(el, ctx);
});

document.addEventListener("change", (e) => {
  const el = e.target;
  if (!el.dataset?.bind) return;
  applyBind(el);
  if (state.tab === "shop") scheduleShop();
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  const el = e.target;
  if (!el.dataset?.enter) return;
  e.preventDefault();
  VIEWS[state.tab]?.onEnter?.(el, ctx);
});

/* ---------------------------------------------------------------- 启动 */
function errorCard(message) {
  return `
  <section class="card">
    <h2>读不到规则与数据</h2>
    <p class="sub">前端只做展示，数据全部来自服务端；这条消息通常是后端没起来。</p>
    <div class="note warn">${esc(message)}</div>
    <div class="actions"><button class="btn primary" id="retry">重试</button></div>
    <p class="sub" style="margin-top:12px;font-size:12px">
      本地调试：<code>python server/main.py</code>，再访问 <code>http://localhost:8000</code>。
    </p>
  </section>`;
}

function buildTabs() {
  // 编号是版式的一部分：三页像案卷的三章，01 / 02 / 03
  document.getElementById("tabs").innerHTML = ORDER.map((k, i) => {
    const on = state.tab === k;
    return `<button class="tab" role="tab" data-tab="${k}" aria-selected="${on}"
      tabindex="${on ? 0 : -1}"><span class="tab-no">${String(i + 1).padStart(
        2,
        "0"
      )}</span>${VIEWS[k].label}</button>`;
  }).join("");
}

async function boot() {
  loadState();
  buildTabs();
  const root = document.getElementById("view");
  root.innerHTML = `<section class="card"><h2>加载规则</h2>${skeleton(5)}</section>`;

  if (!VIEWS[state.tab]) state.tab = "today";

  try {
    ctx.catalog = await api.catalog();
    ctx.recipeMap = Object.fromEntries(ctx.catalog.recipes.map((r) => [r.id, r]));
  } catch (e) {
    root.innerHTML = errorCard(e.message);
    document.getElementById("retry")?.addEventListener("click", boot);
    return;
  }

  document.getElementById("foot-meta").textContent =
    `${ctx.catalog.recipes.length} 道菜 · ${ctx.catalog.ingredients.length} 项食材 · 价格按定位实时折算`;

  render();
  go(state.tab);
  locate(); // 后台查定位，不挡首屏；回来后自己重算
}

boot();
