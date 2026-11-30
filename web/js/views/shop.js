import { patch, state } from "../store.js";
import { empty, esc, money, money1, pair, skeleton, toast, urgencyTag } from "../ui.js";

export const label = "采购";

function recipeName(ctx, idOrName) {
  return ctx.recipeMap[idOrName]?.name || idOrName;
}

/* ---------------------------------------------------------------- 定位块 */
/** 天气徽标的颜色：暴雨/高温要抢眼，寒潮次之，未报最弱。 */
function weatherTag(kind, name) {
  const cls = kind === "rainstorm" || kind === "heat" ? "hot" : kind === "coldwave" ? "" : "cool";
  return `<span class="tag ${cls}">${esc(name)}</span>`;
}

function tunePanel(ctx, open) {
  const locOpts = [
    `<option value="">跟定位走</option>`,
    ...Object.entries(ctx.catalog.locations).map(
      ([k, v]) =>
        `<option value="${k}" ${state.locationOverride === k ? "selected" : ""}>${esc(v.name)}</option>`
    ),
  ].join("");

  const wxOpts = [
    `<option value="">跟天气走</option>`,
    `<option value="none" ${state.weatherOverride === "none" ? "selected" : ""}>不折算天气</option>`,
    ...ctx.catalog.weather.map(
      (w) =>
        `<option value="${w.id}" ${state.weatherOverride === w.id ? "selected" : ""}>强制按${esc(
          w.name
        )}</option>`
    ),
  ].join("");

  return `
  <details class="tune" ${open ? "open" : ""}>
    <summary>识别不对？手动指定</summary>
    <div class="grid-2" style="margin-top:10px">
      <div class="field">
        <div class="field-head"><label for="ov-location">价格档</label></div>
        <select id="ov-location" data-bind="locationOverride">${locOpts}</select>
      </div>
      <div class="field">
        <div class="field-head"><label for="ov-weather">天气</label></div>
        <select id="ov-weather" data-bind="weatherOverride">${wxOpts}</select>
      </div>
    </div>
    <p class="sub" style="margin:0;font-size:11.5px">
      价格档只改地区系数（一线 1.0 / 二线 0.88–0.96 / 产地 0.8–0.9）；天气只改生鲜的季节外溢价。
    </p>
    ${
      state.locationOverride || state.weatherOverride
        ? `<div class="actions" style="margin-top:8px">
             <button class="btn ghost small" data-act="auto-loc">恢复自动</button>
           </div>`
        : ""
    }
  </details>`;
}

function locality(ctx) {
  const L = ctx.local;

  if (ctx.busy.local && !L) {
    return `<div class="loc"><div class="loc-pending">
      <span class="loc-pin" aria-hidden="true">◉</span>正在定位，顺便取当地天气…
    </div></div>`;
  }

  if (!L) {
    return `
    <div class="loc">
      <div class="note warn" style="margin-top:0">
        <b>没拿到定位</b>：${esc(ctx.localError || "浏览器没有返回坐标")}。
        下面按「本月 · 不折算天气 · 一线基准价」算，数字仍然可用。
      </div>
      ${tunePanel(ctx, true)}
      <div class="loc-foot">
        <button class="btn ghost small" data-act="relocal">再试一次定位</button>
      </div>
    </div>`;
  }

  // 手动指定优先：徽标与说明必须跟着「实际用于算价的」走，否则会和下面的清单打架
  const ovLoc = state.locationOverride ? ctx.catalog.locations[state.locationOverride]?.name : "";
  const ovWxId = state.weatherOverride;
  const ovWx =
    ovWxId === "none"
      ? "不折算天气"
      : ovWxId
        ? ctx.catalog.weather.find((w) => w.id === ovWxId)?.name
        : "";
  const manual = [ovLoc, ovWx].filter(Boolean).join(" / ");
  const kind = ovWxId && ovWxId !== "none" ? ovWxId : ovWxId === "none" ? "none" : L.kind;
  const weatherName = ovWx || L.weatherName;
  const weatherWhy = ovWxId ? "手动指定，当地预报不参与折算" : L.reason;

  const src = L.source === "ip" ? "IP 粗定位" : "";
  const tail = manual ? `手动 ${manual}` : src || L.locationName;
  const where = L.city
    ? `<b>${esc(L.city)}</b><span class="loc-sub">${esc(
        [L.region, `${L.month} 月`, tail].filter(Boolean).join(" · ")
      )}</span>`
    : `<b>已定位</b><span class="loc-sub">${esc(`${L.month} 月 · ${tail}`)}</span>`;

  return `
  <div class="loc">
    <div class="loc-top">
      <span class="loc-pin" aria-hidden="true">◉</span>
      <div class="loc-where">${where}</div>
      <span class="loc-temp">${
        Number.isFinite(L.tempC) ? `${Math.round(L.tempC)} ℃` : "—"
      }<small>${esc(L.codeLabel)}</small></span>
    </div>

    <div class="loc-reason">
      ${weatherTag(kind, weatherName)}<span>${esc(weatherWhy)}</span>
    </div>

    <div class="loc-foot">
      <span class="hint" style="font-size:11px">
        ${L.locationGuess ? esc(L.locationWhy) : `价格档 ${esc(L.locationName)}`}
      </span>
      <button class="btn ghost small" data-act="relocal" ${ctx.busy.local ? "disabled" : ""}>
        ${ctx.busy.local ? "定位中…" : "重新定位"}
      </button>
    </div>

    ${tunePanel(ctx, false)}
    ${
      ctx.localError
        ? `<div class="note warn" style="margin-top:8px">这次刷新没成功：${esc(
            ctx.localError
          )}，下面沿用上一次的结果。</div>`
        : ""
    }
  </div>`;
}

/* ---------------------------------------------------------------- 控制卡 */
function controlCard(ctx) {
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

  // 超市：三家分开列，最后一项不是店，是「按品项分工」的报价规则
  const chOpts = [
    ...Object.entries(ctx.catalog.channels).map(
      ([k, v]) =>
        `<option value="${k}" ${state.channel === k ? "selected" : ""}>${esc(v.name)}</option>`
    ),
    `<option value="auto" ${state.channel === "auto" ? "selected" : ""}>按品项分工（三家混买）</option>`,
  ].join("");

  const chNote =
    state.channel === "auto"
      ? "每项去它该去的店，清单按店拆开；总价最低，但要跑三家。"
      : ctx.catalog.channels[state.channel]?.note || "";

  const dishNames = ctx.catalog.recipes
    .map((r) => `<option value="${esc(r.name)}"></option>`)
    .join("");

  return `
  <section class="card">
    <div class="row-between">
      <h2>采购</h2>
      <span class="hint">${esc(ctx.catalog.currency || "CNY")}</span>
    </div>
    <p class="sub">每周固定周转是底价，与这周做哪几道菜无关；自选菜只在它之上补差额。金额按所选超市的挂牌价算，已含季节、天气与损耗折价。</p>

    <div class="seg" role="group" aria-label="采购来源">
      <button data-act="mode" data-mode="baseline" aria-pressed="${state.shopMode === "baseline"}">固定周转</button>
      <button data-act="mode" data-mode="dishes" aria-pressed="${state.shopMode === "dishes"}">加自选菜</button>
    </div>

    ${
      state.shopMode === "dishes"
        ? `<div class="field">
             <div class="field-head"><label for="dish-input">自选菜</label><span class="hint">同一味料先求和再取整，不逐菜买</span></div>
             <div class="chips" id="dish-chips">${dishChips}</div>
             <input id="dish-input" type="text" list="dish-list" autocomplete="off"
               placeholder="输入菜名，回车加入" data-enter="dish" style="margin-top:8px" />
             <datalist id="dish-list">${dishNames}</datalist>
           </div>`
        : `<p class="sub" style="margin:0 0 4px;font-size:12px">
             固定周转共 ${ctx.catalog.weeklyBaseline?.items?.length ?? "—"} 项，每周都买、不随菜单变。想加菜就切到「加自选菜」。
           </p>`
    }

    ${locality(ctx)}

    <div class="field" style="margin-top:14px">
      <div class="field-head"><label for="channel">超市</label><span class="hint">${esc(chNote)}</span></div>
      <select id="channel" data-bind="channel">${chOpts}</select>
    </div>
  </section>`;
}

/* ---------------------------------------------------------------- 清单 */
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
    )}</div></section>`;
  }

  const b = d.basket;
  const shelfMap = new Map((d.shelf?.rows || []).map((r) => [r.id, r]));
  const groups = groupByChannel(b.rows);
  const noDish = state.shopMode === "dishes" && !state.dishes.length;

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
      <span class="hint">${b.month} 月 · ${esc(b.weatherName || (ctx.local ? "未见异常" : "未报天气"))}</span>
    </div>
    <p class="sub">${esc(b.locationName)} · ${b.items} 个品类 / ${b.units} 件</p>

    ${body}

    <div class="total-bar">
      <span>合计（含损耗前）</span>
      <b>${money(b.total)}</b>
    </div>
    <dl class="kv" style="margin-top:10px">
      <dt>折算到口成本</dt><dd>${money(b.effective)}</dd>
      ${
        b.baseline.items
          ? `<dt>其中固定周转</dt><dd>${b.baseline.items} 项 · ${money1(b.baseline.mid)}</dd>`
          : ""
      }
    </dl>
    ${
      noDish
        ? `<div class="note">还没选菜，这一份就是纯固定周转。要按菜单加量，先切到「加自选菜」。</div>`
        : ""
    }
    <div class="note" style="border-color:var(--line-strong);background:var(--surface-2);color:var(--ink-2)">
      「折算到口」把损耗摊进去；只看标价会误判「量大价低」。固定周转每周都买，加菜只补差额，不叠加。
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
  if (act === "relocal") {
    ctx.retryLocal();
    return;
  }
  if (act === "auto-loc") {
    patch({ locationOverride: "", weatherOverride: "" });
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
