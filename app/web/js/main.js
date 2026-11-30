import { api } from "./api.js";
import { load as loadState, patch, state } from "./store.js";
import { esc, skeleton } from "./ui.js";
import * as today from "./views/today.js";
import * as shop from "./views/shop.js";
import * as weeks from "./views/weeks.js";
import * as refs from "./views/refs.js";

const VIEWS = { today, shop, weeks, refs };
const ORDER = ["today", "shop", "weeks", "refs"];
const NUM_BINDS = new Set(["proteinMin", "minutes", "sodiumMaxPerDish", "week", "month"]);

const ctx = {
  state,
  catalog: null,
  recipeMap: {},
  data: { today: null, shop: null, refs: null },
  busy: { today: false, shop: false, refs: false },
  render,
  go,
  compose,
  loadShop,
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

/* ---------------------------------------------------------------- 数据 */
async function compose() {
  if (ctx.busy.today) return;
  ctx.busy.today = true;
  render();
  try {
    ctx.data.today = await api.compose({
      kcal: state.kcal === "" ? null : state.kcal,
      proteinMin: state.proteinMin,
      sodiumMaxPerDish: state.sodiumMaxPerDish,
      minutes: state.minutes,
      have: state.have,
      allowSemi: state.allowSemi,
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

async function loadShop() {
  if (state.shopMode === "dishes" && !state.dishes.length) {
    ctx.data.shop = { basket: null, shelf: null, split: null, fruit: null, error: "自选菜还是空的" };
    render();
    return;
  }
  ctx.busy.shop = true;
  render();

  const body = {
    week: state.week,
    month: state.month,
    weather: state.weather,
    location: state.location,
    channel: state.channel,
  };
  if (state.shopMode === "dishes") body.dishes = state.dishes;

  const [b, sw, sp, fr] = await Promise.allSettled([
    api.basket(body),
    api.shelfWeek(body),
    api.shelfSplit(body),
    api.fruit({ month: state.month }),
  ]);

  const pick = (r) => (r.status === "fulfilled" ? r.value : null);
  const firstErr = [b, sw, sp, fr].find((r) => r.status === "rejected");

  ctx.data.shop = {
    basket: pick(b),
    shelf: pick(sw),
    split: pick(sp),
    fruit: pick(fr),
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
  else if (el.type === "number" || el.type === "range") value = el.value === "" ? "" : Number(el.value);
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
      本地调试：<code>python app/server/app.py</code>，再访问 <code>http://localhost:8000</code>。
    </p>
  </section>`;
}

function buildTabs() {
  document.getElementById("tabs").innerHTML = ORDER.map(
    (k) =>
      `<button class="tab" role="tab" data-tab="${k}" aria-selected="${
        state.tab === k
      }" tabindex="${state.tab === k ? 0 : -1}">${VIEWS[k].label}</button>`
  ).join("");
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
    `${ctx.catalog.recipes.length} 道菜 · ${ctx.catalog.ingredients.length} 项食材 · ${ctx.catalog.weeks.length} 周`;

  render();
  go(state.tab);
}

boot();
