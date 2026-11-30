import { patch, state } from "../store.js";
import { empty, esc, money, money1, pair, skeleton, toast, urgencyTag } from "../ui.js";

export const id = "shop";
export const label = "采购";

const WEATHER_LABEL = { none: "未报天气", heat: "高温", rainstorm: "暴雨 / 台风", coldwave: "寒潮" };

function recipeName(ctx, idOrName) {
  return ctx.recipeMap[idOrName]?.name || idOrName;
}

function controlCard(ctx) {
  const weeks = ctx.catalog.weeks
    .map(
      (w) =>
        `<option value="${w.week}" ${Number(state.week) === w.week ? "selected" : ""}>第 ${w.week} 周 · ${esc(
          w.theme
        )}</option>`
    )
    .join("");

  const dishChips = state.dishes.length
    ? state.dishes
        .map(
          (d) =>
            `<span class="chip">${esc(recipeName(ctx, d))}<button type="button" data-act="rm-dish" data-dish="${esc(
              d
            )}" aria-label="移除">×</button></span>`
        )
        .join("")
    : `<span class="hint" style="font-size:12px;color:var(--muted)">还没有自选菜。在「今晚吃什么」里组一餐点「加进采购」，或下面手动加。</span>`;

  const monthOpts = Array.from({ length: 12 }, (_, i) => i + 1)
    .map((m) => `<option value="${m}" ${Number(state.month) === m ? "selected" : ""}>${m} 月</option>`)
    .join("");

  const weatherOpts = Object.entries(WEATHER_LABEL)
    .map(([k, v]) => `<option value="${k}" ${state.weather === k ? "selected" : ""}>${v}</option>`)
    .join("");

  const locOpts = Object.entries(ctx.catalog.locations)
    .map(
      ([k, v]) =>
        `<option value="${k}" ${state.location === k ? "selected" : ""}>${esc(v.name)}</option>`
    )
    .join("");

  const chOpts = [
    `<option value="auto" ${state.channel === "auto" ? "selected" : ""}>按三家分工</option>`,
    ...Object.entries(ctx.catalog.channels).map(
      ([k, v]) =>
        `<option value="${k}" ${state.channel === k ? "selected" : ""}>${esc(v.name)}</option>`
    ),
  ].join("");

  const dishNames = ctx.catalog.recipes
    .map((r) => `<option value="${esc(r.name)}"></option>`)
    .join("");

  return `
  <section class="card">
    <div class="row-between">
      <h2>采购</h2>
      <span class="hint">${esc(ctx.catalog.currency || "CNY")}</span>
    </div>
    <p class="sub">采购只认固定周转，不认某一周菜谱。金额已含渠道、季节、天气与损耗折价。</p>

    <div class="seg" role="group" aria-label="采购来源">
      <button data-act="mode" data-mode="week" aria-pressed="${state.shopMode === "week"}">按周表</button>
      <button data-act="mode" data-mode="dishes" aria-pressed="${state.shopMode === "dishes"}">自选菜</button>
    </div>

    ${
      state.shopMode === "week"
        ? `<div class="field">
             <div class="field-head"><label for="week">哪一周</label><span class="hint">周表是练习集，不是菜单</span></div>
             <select id="week" data-bind="week">${weeks}</select>
           </div>`
        : `<div class="field">
             <div class="field-head"><label for="dish-input">自选菜</label><span class="hint">这一餐买几盒，不含每周基线</span></div>
             <div class="chips" id="dish-chips">${dishChips}</div>
             <input id="dish-input" type="text" list="dish-list" autocomplete="off"
               placeholder="输入菜名，回车加入" data-enter="dish" style="margin-top:8px" />
             <datalist id="dish-list">${dishNames}</datalist>
           </div>`
    }

    <div class="grid-3">
      <div class="field">
        <div class="field-head"><label for="month">月份</label></div>
        <select id="month" data-bind="month">${monthOpts}</select>
      </div>
      <div class="field">
        <div class="field-head"><label for="weather">天气</label></div>
        <select id="weather" data-bind="weather">${weatherOpts}</select>
      </div>
      <div class="field">
        <div class="field-head"><label for="location">地点</label></div>
        <select id="location" data-bind="location">${locOpts}</select>
      </div>
    </div>

    <div class="field">
      <div class="field-head"><label for="channel">渠道</label><span class="hint">默认按品项分工，不是谁最便宜</span></div>
      <select id="channel" data-bind="channel">${chOpts}</select>
    </div>
  </section>`;
}

function groupByChannel(rows) {
  const out = new Map();
  for (const r of rows) {
    if (!out.has(r.channel)) out.set(r.channel, { key: r.channel, name: r.channelName, rows: [] });
    out.get(r.channel).rows.push(r);
  }
  return [...out.values()];
}

function basketCards(ctx) {
  const d = ctx.data.shop;
  if (ctx.busy.shop && !d) {
    return `<section class="card"><h2>清单</h2>${skeleton(6)}</section>`;
  }
  if (!d) {
    return `<section class="card"><h2>清单</h2>${empty("还没有结果")}</section>`;
  }
  if (!d.basket) {
    return `<section class="card"><h2>清单</h2><div class="note warn">${esc(
      d.error || "这一份算不出来"
    )}</div><p class="sub" style="margin-top:12px">${
      state.shopMode === "dishes"
        ? "先在「今晚吃什么」组一餐，或切到「按周表」。"
        : "换一周试试，或检查数据是否完整。"
    }</p></section>`;
  }

  const b = d.basket;
  const shelfMap = new Map((d.shelf?.rows || []).map((r) => [r.id, r]));
  const groups = groupByChannel(b.rows);

  const body = groups
    .map((g) => {
      const ch = b.byChannel[g.key] || {};
      return `
      <div class="ch-group">
        <div class="ch-head"><span>${esc(g.name)}</span><span>${money(ch.subtotal)}</span></div>
        <table class="tbl">
          <thead><tr><th>品名</th><th class="num">包数</th><th class="num">小计</th></tr></thead>
          <tbody>
          ${g.rows
            .map((r) => {
              const sh = shelfMap.get(r.id);
              const tags = [
                r.baselineUnits ? `<span class="tag cool">固定周转</span>` : "",
                sh ? urgencyTag(sh.action) : "",
              ].join("");
              return `<tr>
                <td class="name">${esc(r.name)}${tags}
                  <div class="meta" style="font-size:11.5px;color:var(--muted);margin-top:2px">
                    ${esc(r.pack)} · 单价 ${money(r.price)}
                  </div>
                </td>
                <td class="num">${r.units}</td>
                <td class="num">${money(r.subtotal)}</td>
              </tr>`;
            })
            .join("")}
          </tbody>
        </table>
      </div>`;
    })
    .join("");

  return `
  <section class="card">
    <div class="row-between">
      <h2>${esc(b.label)}</h2>
      <span class="hint">${b.month} 月 · ${esc(WEATHER_LABEL[state.weather] || "")}</span>
    </div>
    <p class="sub">${esc(b.locationName)}${b.weatherName ? ` · ${esc(b.weatherName)}` : ""} · ${
    b.items
  } 个品类 / ${b.units} 件</p>

    ${body}

    <div class="total-bar">
      <span>合计（含损耗前）</span>
      <b>${money(b.total)}</b>
    </div>
    <dl class="kv" style="margin-top:10px">
      <dt>折算到口成本</dt><dd>${money(b.effective)}</dd>
      ${
        b.baseline.items
          ? `<dt>固定周转</dt><dd>${b.baseline.items} 项 · ${money1(b.baseline.mid)}</dd>`
          : ""
      }
    </dl>
    <div class="note" style="border-color:var(--line-strong);background:var(--surface-2);color:var(--ink-2)">
      「折算到口」把损耗摊进去；只看标价会误判「量大价低」。固定周转每周都买，与抽到哪几道菜无关。
    </div>
  </section>`;
}

function splitCard(ctx) {
  const s = ctx.data.shop?.split;
  if (!s) return "";
  if (!s.rows.length) {
    return `<section class="card"><h2>分装</h2><p class="sub">这轮没有撑不到下轮采购的项，不用拆。</p></section>`;
  }
  return `
  <section class="card">
    <h2>必须分装</h2>
    <p class="sub">保鲜期撑不到下轮采购、又冻得住的才拆。不在这张表里的不用动。</p>
    <table class="tbl">
      <thead><tr><th>品名</th><th class="num">件数</th><th class="num">冻住</th></tr></thead>
      <tbody>
        ${s.rows
          .map(
            (r) => `<tr>
              <td class="name">${esc(r.name)}
                <div class="meta" style="font-size:11.5px;color:var(--muted)">
                  室温有效 ${r.effectiveDays} 天 · 可吃 ${pair(r.meals, " 餐")} · 建议 ${r.units} 件分袋
                </div>
              </td>
              <td class="num">${r.units}</td>
              <td class="num">${r.freezerDays ?? "—"} 天</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>
    <div class="note">拆完分袋压平再冻：一袋一顿，别冻成一大块，解冻次数决定口感。</div>
  </section>`;
}

function fruitCard(ctx) {
  const f = ctx.data.shop?.fruit;
  if (!f) return "";
  return `
  <section class="card">
    <div class="row-between">
      <h2>水果</h2>
      <span class="hint">${f.month} 月 · ${f.days} 天</span>
    </div>
    <p class="sub">每日 ${f.dailyG} g 是可食部；毛重要除以可食率。这周目标 ${f.targetEdibleG} g 可食，实得 ${f.totalEdibleG} g，毛重 ${f.totalGrossG} g（约 ${f.jin} 斤）。</p>
    <table class="tbl">
      <thead><tr><th>品种</th><th class="num">毛重</th><th class="num">先吃</th></tr></thead>
      <tbody>
        ${f.rows
          .map(
            (r) => `<tr>
              <td class="name">${esc(r.name)}
                <div class="meta" style="font-size:11.5px;color:var(--muted)">
                  ${esc(r.pieces)} · 可食 ${r.edibleG} g${r.season ? " · 应季" : ""}
                </div>
              </td>
              <td class="num">${r.grossG} g</td>
              <td class="num">${pair(r.window, " 天")}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>
    <div class="total-bar"><span>这一周水果</span><b>${money(f.costCNY)}</b></div>
  </section>`;
}

export function template(ctx) {
  return controlCard(ctx) + basketCards(ctx) + splitCard(ctx) + fruitCard(ctx);
}

export function onAction(act, el, ctx) {
  if (act === "mode") {
    patch({ shopMode: el.dataset.mode });
    ctx.render();
    ctx.loadShop();
    return;
  }
  if (act === "rm-dish") {
    patch({ dishes: state.dishes.filter((x) => x !== el.dataset.dish) });
    ctx.render();
    ctx.loadShop();
  }
}

export function onEnter(el, ctx) {
  if (el.dataset.enter !== "dish") return;
  const name = el.value.trim();
  if (!name) return;
  const hit =
    ctx.catalog.recipes.find((r) => r.name === name) ||
    ctx.catalog.recipes.find((r) => name.includes(r.name) || r.name.includes(name));
  if (!hit) {
    toast(`库里没有「${name}」，先看菜名清单`, "err");
    return;
  }
  if (state.dishes.includes(hit.id)) {
    el.value = "";
    return;
  }
  patch({ dishes: [...state.dishes, hit.id], shopMode: "dishes" });
  ctx.render();
  ctx.loadShop();
  document.getElementById("dish-input")?.focus();
}
