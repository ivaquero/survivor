import { patch, state } from "../store.js";
import { esc, skeleton, toast } from "../ui.js";

export const label = "今晚吃什么";

const SODIUM_OPTS = [200, 300, 400, 600];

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
        <label for="sodiumMaxPerDish">单菜加盐上限</label>
        <span class="hint">每道菜记 0.3 g 盐 = 120 mg，不含食材自带</span>
      </div>
      <select id="sodiumMaxPerDish" data-bind="sodiumMaxPerDish">
        ${SODIUM_OPTS.map(
          (n) =>
            `<option value="${n}" ${Number(state.sodiumMaxPerDish) === n ? "selected" : ""}>${n} mg${
              n === 200 ? "（偏严：库里每道菜加盐 120 mg）" : n === 300 ? "（默认）" : ""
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
        d.sodiumBasis === "label" ? " · 按标签估" : ""
      }</div>
      <div class="meta">${esc(d.key)}</div>
    </div>
    <div class="nums">
      <b>${d.kcal}</b> kcal<br />
      蛋白 ${d.proteinG} g<br />
      <span class="${d.sodiumBasis === "label" ? "na" : ""}">钠 ${esc(d.sodiumLabel)}</span>
    </div>
  </div>`;
}

function barRow(label, part, unit) {
  const num = (x) => (Number.isInteger(x) ? x : x.toFixed(1));
  const width = Math.min(100, part.pct);
  return `
    <div class="day-row">
      <span class="t">${label}</span>
      <span class="bar"><i style="width:${width}%" data-over="${part.pct > 100 ? 1 : 0}"></i></span>
      <span class="n"><b>${part.pct}%</b><span>剩 ${num(part.left)} ${unit}</span></span>
    </div>`;
}

/**
 * 今天这一层。判据按天定，只显示一餐的数字等于让用户自己心算另外两餐。
 * 三条都是后端算好的：前端只负责画宽度，不乘任何系数。
 *
 * 钠这一行是三段相加的：这一餐、固定的早餐、撒盐预留。「下一餐最多」才是可执行
 * 的那个数——只报剩余会让人以为下一餐可以放开吃，而它同样受单餐上限约束。
 */
function dayCard(day, energy) {
  const over = day.sodium.pct > 100 || day.oil.pct > 100 || day.kcal.pct > 100;
  return `
  <div class="day">
    <div class="row-between">
      <b>今天</b>
      <span class="hint">含早餐 ${day.breakfastKcal} kcal、水果 ${day.fruitKcal} kcal、撒盐预留 ${day.reserveMg} mg</span>
    </div>
    ${barRow("钠", day.sodium, "mg")}
    ${barRow("油", day.oil, "g")}
    ${barRow("热量", day.kcal, "kcal")}
    <p class="sub" style="margin:6px 0 0;font-size:12px">
      钠 = 一餐 ${day.sodium.meal.used} + 早餐 ${day.sodium.breakfast} + 预留 ${day.sodium.reserve} mg
      · 下一餐上限 <b>${day.sodium.nextMealCap} mg</b>
    </p>
    <p class="sub" style="margin:6px 0 0;font-size:12px">
      供能比 蛋白 ${energy.proteinPct}% · 脂肪 ${energy.fatPct}% · 碳水 ${energy.carbPct}%
      （判据 脂肪 ≤${energy.fatMaxPct}%、碳水 ≥${energy.carbMinPct}%）
    </p>
    ${
      over
        ? `<div class="note warn" style="margin-top:8px">已经超了某项日额度，下一餐按「下一餐最多」那一行倒推。</div>`
        : ""
    }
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
    ? `<div class="note">${esc(r.semi.join("、"))} 的钠与热量按包装标示估（表里的 ≈ 就是这个意思），品牌间可达 2 倍。以实物标签为准，半份上桌就折半。</div>`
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
      <div class="metric"><div class="k">脂肪供能</div><div class="v">${r.energy.fatPct}<small> %</small></div></div>
    </div>

    ${dayCard(r.day, r.energy)}

    <div class="judge">${esc(r.judge)}</div>
    ${r.note ? `<div class="note">${esc(r.note)}</div>` : ""}
    ${semiNote}

    <div class="actions">
      <button class="btn" data-act="to-purchase">把这餐加进采购</button>
      <button class="btn ghost" data-act="copy-meal">复制成文本</button>
    </div>
    <p class="sub" style="margin:10px 0 0;font-size:12px">
      偏差 ${dev > 0 ? "+" : ""}${dev}% · 单菜加盐上限 ${r.limits.sodiumMaxPerDish} mg · 蛋白下限 ${r.limits.proteinMin} g ·
      同样的条件只会得到同一组菜，想换就改条件。
    </p>
  </section>`;
}

export function template(ctx) {
  return formCard(ctx) + resultCard(ctx);
}

export function onAction(act, el, ctx) {
  if (act === "compose") {
    ctx.compose();
    return;
  }
  if (act === "reset-form") {
    patch({
      proteinMin: 40,
      sodiumMaxPerDish: 300,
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
        (d) =>
          `- ${d.role}｜${d.name}｜${d.qty}｜${d.method} ${d.params}｜${d.kcal} kcal｜蛋白 ${d.proteinG} g｜钠 ${d.sodiumLabel}`
      ),
      `酱汁：${r.sauce.name}：${r.sauce.ratio}`,
      `合计 ${r.totals.kcal} kcal / 蛋白 ${r.totals.proteinG} g / 钠 ${r.totals.sodiumMg} mg（占日额度 ${r.derived.sodiumDayPct}%，含早餐与撒盐预留；下一餐最多 ${r.derived.sodiumNextMealCap} mg）`,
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
