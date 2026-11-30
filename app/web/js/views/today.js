import { patch, state } from "../store.js";
import { esc, money, skeleton, toast } from "../ui.js";

export const id = "today";
export const label = "今晚吃什么";

const SODIUM_OPTS = [400, 600, 800, 1000];

function formCard(ctx) {
  const chips = state.have.length
    ? state.have
        .map(
          (name) =>
            `<span class="chip">${esc(name)}<button type="button" data-act="rm-have" data-name="${esc(
              name
            )}" aria-label="移除 ${esc(name)}">×</button></span>`
        )
        .join("")
    : `<span class="hint" style="font-size:12px;color:var(--muted)">没填就按「只用调料也能做的菜」算</span>`;

  const names = [...ctx.catalog.ingredients, ...ctx.catalog.pantry]
    .map((i) => `<option value="${esc(i.name)}"></option>`)
    .join("");

  return `
  <section class="card">
    <div class="row-between">
      <h2>条件</h2>
      <button class="btn ghost small" data-act="reset-form">恢复默认</button>
    </div>
    <p class="sub">没给的按默认走：一人、平底锅 + 汤锅 + 烤箱、三家渠道、日常吃法。不用为了填满而编。</p>

    <div class="field">
      <div class="field-head">
        <label for="kcal">目标热量</label>
        <span class="hint">留空则按菜库中位组合推导</span>
      </div>
      <input id="kcal" type="number" inputmode="numeric" min="100" max="3000" step="10"
        placeholder="自动" value="${esc(state.kcal)}" data-bind="kcal" />
    </div>

    <div class="field">
      <div class="field-head">
        <label for="proteinMin">蛋白下限</label>
        <span class="val" id="val-proteinMin">${state.proteinMin} g</span>
      </div>
      <input id="proteinMin" type="range" min="20" max="60" step="5"
        value="${state.proteinMin}" data-bind="proteinMin" />
    </div>

    <div class="field">
      <div class="field-head">
        <label for="minutes">最长单菜用时</label>
        <span class="val" id="val-minutes">${state.minutes} 分</span>
      </div>
      <input id="minutes" type="range" min="10" max="45" step="5"
        value="${state.minutes}" data-bind="minutes" />
    </div>

    <div class="field">
      <div class="field-head">
        <label for="sodiumMaxPerDish">单菜钠上限</label>
        <span class="hint">每道菜记 1 g 盐 = 400 mg</span>
      </div>
      <select id="sodiumMaxPerDish" data-bind="sodiumMaxPerDish">
        ${SODIUM_OPTS.map(
          (n) =>
            `<option value="${n}" ${Number(state.sodiumMaxPerDish) === n ? "selected" : ""}>${n} mg${
              n === 400 ? "（库里最低档，再低必然无解）" : n === 800 ? "（默认）" : ""
            }</option>`
        ).join("")}
      </select>
    </div>

    <div class="field">
      <div class="field-head">
        <label for="have-input">冰箱里有什么</label>
        <span class="hint">调料算常备，不用填</span>
      </div>
      <div class="chips" id="have-chips">${chips}</div>
      <input id="have-input" type="text" list="ing-list" autocomplete="off"
        placeholder="输入食材名，回车加入" data-enter="have" style="margin-top:8px" />
      <datalist id="ing-list">${names}</datalist>
    </div>

    <label class="check">
      <input type="checkbox" data-bind="allowSemi" ${state.allowSemi ? "checked" : ""} />
      允许半成品当蛋白项
    </label>

    <div class="actions">
      <button class="btn primary" data-act="compose" ${ctx.busy.today ? "disabled" : ""}>
        ${ctx.busy.today ? "正在组合…" : "组一餐"}
      </button>
    </div>
  </section>`;
}

function dishRow(d) {
  return `
  <div class="dish">
    <span class="role">${esc(d.role)}</span>
    <div>
      <div class="name">${esc(d.name)}</div>
      <div class="meta">${esc(d.qty)} · ${esc(d.method)} ${esc(d.params)} · ${d.minutes} 分${
    d.line === "semi" ? " · 半成品" : ""
  }</div>
      <div class="meta">${esc(d.key)}</div>
    </div>
    <div class="nums">
      <b>${d.kcal}</b> kcal<br />
      蛋白 ${d.proteinG} g<br />
      <span class="${d.line === "semi" ? "na" : ""}">钠 ${esc(d.sodiumLabel)}</span>
    </div>
  </div>`;
}

function resultCard(ctx) {
  const r = ctx.data.today;

  if (ctx.busy.today && !r) {
    return `<section class="card"><h2>这一餐</h2><p class="sub">按约束筛组合，取热量最接近目标的那一组。</p>${skeleton(
      5
    )}</section>`;
  }

  if (!r) {
    return `<section class="card"><h2>这一餐</h2><p class="sub">点「组一餐」，会先按单菜钠、蛋白、用时三个硬条件筛，再挑热量最接近的。</p><div class="empty">还没有结果</div></section>`;
  }

  if (r.ok === false) {
    return `
    <section class="card">
      <h2>凑不出一餐</h2>
      <div class="note warn">${esc(r.reason)}</div>
      <p class="sub" style="margin-top:12px">建议顺序：放宽用时 → 补冰箱缺的那一格 → 提高单菜钠上限。钠与蛋白是这一餐的性质，别先动它们。</p>
    </section>`;
  }

  const t = r.totals;
  const dev = r.derived.kcalDeviationPct;
  const semiNote = r.semi.length
    ? `<div class="note">${esc(r.semi.join("、"))} 是半成品：包装自带的钠与热量未计入上表，按标签补，半份上桌就折半加。</div>`
    : "";

  return `
  <section class="card">
    <div class="row-between">
      <h2>这一餐</h2>
      <span class="hint">目标 ${r.targetKcal} kcal</span>
    </div>
    <p class="sub">${r.dishes.length} 道 · 最长 ${t.minutes} 分钟 · ${
    r.relax === "time" ? "已放宽用时" : "按时做完"
  } · 共 ${t.servingG} g</p>

    ${r.dishes.map(dishRow).join("")}

    <div class="sauce">
      <b>${esc(r.sauce.name)}</b>：${esc(r.sauce.ratio)}
    </div>

    <div class="metrics">
      <div class="metric"><div class="k">热量</div><div class="v">${t.kcal}<small> kcal</small></div></div>
      <div class="metric"><div class="k">蛋白</div><div class="v">${t.proteinG}<small> g</small></div></div>
      <div class="metric"><div class="k">钠</div><div class="v">${t.sodiumMg}<small> mg</small></div></div>
      <div class="metric"><div class="k">占日钠限</div><div class="v">${r.derived.sodiumSharePct}<small> %</small></div></div>
    </div>

    <div class="judge">${esc(r.judge)}</div>
    ${r.note ? `<div class="note">${esc(r.note)}</div>` : ""}
    ${semiNote}

    <div class="actions">
      <button class="btn" data-act="to-purchase">把这餐加进采购</button>
      <button class="btn" data-act="compose" ${ctx.busy.today ? "disabled" : ""}>换一餐</button>
      <button class="btn ghost" data-act="copy-meal">复制成文本</button>
    </div>
    <p class="sub" style="margin:10px 0 0;font-size:12px">
      偏差 ${dev > 0 ? "+" : ""}${dev}% · 单菜钠上限 ${r.limits.sodiumMaxPerDish} mg · 蛋白下限 ${r.limits.proteinMin} g
    </p>
  </section>`;
}

export function template(ctx) {
  return formCard(ctx) + resultCard(ctx);
}

export function onAction(act, el, ctx) {
  if (act === "compose" || act === "again") {
    ctx.compose();
    return;
  }
  if (act === "reset-form") {
    patch({
      proteinMin: 40,
      sodiumMaxPerDish: 800,
      minutes: 25,
      kcal: "",
      allowSemi: false,
      have: [],
    });
    ctx.render();
    return;
  }
  if (act === "rm-have") {
    const name = el.dataset.name;
    patch({ have: state.have.filter((x) => x !== name) });
    ctx.render();
    return;
  }
  if (act === "to-purchase") {
    const r = ctx.data.today;
    if (!r || !r.ok) return;
    patch({
      dishes: r.dishes.map((d) => d.id),
      shopMode: "dishes",
    });
    toast("已加入自选菜，切到采购页看金额与处理时限");
    ctx.go("shop");
    return;
  }
  if (act === "copy-meal") {
    const r = ctx.data.today;
    if (!r || !r.ok) return;
    const lines = [
      `这一餐（目标 ${r.targetKcal} kcal）`,
      ...r.dishes.map(
        (d) => `- ${d.role}｜${d.name}｜${d.qty}｜${d.method} ${d.params}｜${d.kcal} kcal｜蛋白 ${d.proteinG} g｜钠 ${d.sodiumLabel}`
      ),
      `酱汁：${r.sauce.name}：${r.sauce.ratio}`,
      `合计 ${r.totals.kcal} kcal / 蛋白 ${r.totals.proteinG} g / 钠 ${r.totals.sodiumMg} mg（日限 ${r.derived.sodiumSharePct}%）`,
      r.judge,
    ];
    navigator.clipboard?.writeText(lines.join("\n")).then(
      () => toast("已复制到剪贴板"),
      () => toast("复制失败：浏览器拒绝了剪贴板权限", "err")
    );
  }
}

export function onEnter(el, ctx) {
  if (el.dataset.enter !== "have") return;
  const v = el.value.trim();
  if (!v) return;
  if (state.have.includes(v)) {
    el.value = "";
    return;
  }
  patch({ have: [...state.have, v] });
  ctx.render();
  document.getElementById("have-input")?.focus();
}
