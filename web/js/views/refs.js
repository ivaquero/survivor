import { api } from "../api.js";
import { esc, pair, skeleton, toast } from "../ui.js";

export const label = "参考";

let timer = null;

function convHint() {
  return `<p class="sub" style="margin:6px 0 0">填入任意一项即可换算：盐→钠、油→热量、kJ→kcal、烤箱温度。</p>`;
}

function convResult(r) {
  const rows = [];
  if (r.saltG !== undefined) rows.push(["盐 → 钠", `${r.saltG} g → ${r.sodiumMg} mg`]);
  if (r.saltGFromMg !== undefined)
    rows.push(["钠 → 盐", `${r.sodiumMgFromMg} mg → ${r.saltGFromMg} g`]);
  if (r.oilKcal !== undefined)
    rows.push(["油 → 热量", `${r.oilMl} ml → ${r.oilKcal} kcal / 脂 ${r.oilFatG} g`]);
  if (r.kcal !== undefined) rows.push(["包装能量", `${r.kj} kJ → ${r.kcal} kcal`]);
  if (r.fanC !== undefined)
    rows.push(["风扇烤箱", `${r.celsius} ℃ → 设 ${r.fanC} ℃（${r.fahrenheit} ℉）`]);
  if (!rows.length) return convHint();
  return `<dl class="kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
}

function converterCard() {
  return `
  <section class="card">
    <h2>换算器</h2>
    <p class="sub">这些常数只在 <code>scripts/rules.py</code> 里写一次，界面上不自己乘。</p>
    <div class="grid-2">
      <div class="field">
        <div class="field-head"><label for="cv-salt">盐（g）</label></div>
        <input id="cv-salt" type="number" inputmode="decimal" step="0.1" placeholder="1.0" />
      </div>
      <div class="field">
        <div class="field-head"><label for="cv-oil">油（ml）</label></div>
        <input id="cv-oil" type="number" inputmode="decimal" step="1" placeholder="10" />
      </div>
      <div class="field">
        <div class="field-head"><label for="cv-kj">能量（kJ）</label></div>
        <input id="cv-kj" type="number" inputmode="decimal" step="10" placeholder="1200" />
      </div>
      <div class="field">
        <div class="field-head"><label for="cv-c">烤箱（℃）</label></div>
        <input id="cv-c" type="number" inputmode="numeric" step="5" placeholder="200" />
      </div>
    </div>
    <div id="conv-out" style="margin-top:4px">${convHint()}</div>
    <p class="sub" style="margin:10px 0 0;font-size:11.5px">
      ℉ 是精确换算；烤箱刻度盘取整档，实际设哪个见下面那张对照表。
    </p>
  </section>`;
}

function budgetCard(ref) {
  const b = ref.saltBudget;
  const a = ref.anchor;
  return `
  <section class="card">
    <h2>盐预算与餐盘锚点</h2>
    <p class="sub">WHO 上限每天 ${b.dailyG} g 盐（${b.dailyMg} mg 钠）。盐按菜量 0.15% 给，取到 0.1 g——不按「每道 0.3 g」发。</p>
    <dl class="kv">
      <dt>每天</dt><dd>${b.dailyG} g / ${b.dailyMg} mg</dd>
      <dt>每 100 g 菜</dt><dd>约 ${b.densityPct} g 盐（取到 0.1 g）</dd>
      ${b.doseTable.map((d) => `<dt>${d.servingG} g 一碟</dt><dd>${d.saltG} g / ${d.saltMg} mg</dd>`).join("")}
      <dt>一餐四道合计</dt><dd>≤ ${b.mealCapMg} mg（含食材自带钠）</dd>
      <dt>撒盐预留</dt><dd>每天 ${b.tableSaltMg} mg，进日账</dd>
    </dl>
    <div class="note" style="border-color:var(--line-strong);background:var(--surface-2);color:var(--ink-2)">
      ${esc(b.densityNote)}
    </div>
    <h4 style="margin:16px 0 0;font-size:11px;letter-spacing:.06em;color:var(--muted)">餐盘模型一餐 = ${a.kcal} kcal</h4>
    <dl class="kv" style="margin-top:6px">
      ${a.parts.map((p) => `<dt>${esc(p.role)} ${p.grams} g</dt><dd>${p.kcal} kcal</dd>`).join("")}
      <dt>油 ${a.oilMl} ml</dt><dd>${a.oilKcal} kcal</dd>
    </dl>
    <div class="note" style="border-color:var(--line-strong);background:var(--surface-2);color:var(--ink-2)">
      锚点 ${a.kcal} 是餐盘模型，不是排餐目标。库里每份菜比它大，硬拿它当目标，每餐都会判超标。三个旋钮：${ref.knobs
        .map((k) => `${esc(k.action)} ${k.deltaKcal > 0 ? "+" : ""}${k.deltaKcal} kcal`)
        .join("；")}。
    </div>
  </section>`;
}

function sodiumCard(ref) {
  return `
  <section class="card">
    <h2>钠密度</h2>
    <p class="sub">按每 100 g 计。密度高不等于吃得多：鸡精每 100 g 两万毫克，一次只放 1 g（200 mg）；生抽一次 5 ml（360 mg）。</p>
    ${ref.sodiumRank
      .map(
        (x) => `<div class="bar-row">
          <span>${esc(x.name)}</span>
          <span class="bar"><i style="width:${x.barPct}%"></i></span>
          <span class="n">${pair(x.per100g)}</span>
        </div>`
      )
      .join("")}
    <div class="note">单位 mg/100 g。食盐是基准项，条形按满格截断。</div>
  </section>`;
}

function ovenCard(ref) {
  const p = ref.pizza;
  return `
  <section class="card">
    <h2>烤箱与披萨钠账</h2>
    <p class="sub">英国与欧洲大陆的租房烤箱默认 fan，北美多为上下火；华氏取刻度盘整数档。</p>
    <table class="tbl">
      <thead><tr><th>用途</th><th class="num">上下火</th><th class="num">风扇</th><th class="num">℉</th></tr></thead>
      <tbody>
        ${ref.oven
          .map(
            (r) => `<tr>
              <td class="name">${esc(r.use)}</td>
              <td class="num">${r.conventionalC} ℃</td>
              <td class="num">${r.fanC} ℃</td>
              <td class="num">${r.fahrenheit}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>
    <div class="note warn">
      一张 ${p.grams} g 冷冻披萨整张 ${pair(p.sodiumMg, " mg")} 钠（${pair(p.saltG, " g")} 盐），
      占日上限 ${pair(p.shareOfDailyLimit, "%")}；切半后 ${pair(p.halfSodiumMg, " mg")}。
    </div>
  </section>`;
}

function overseasCard(ref) {
  const o = ref.overseas;
  const dep = ref.asian
    .map(
      (r) =>
        `<span class="tag ${r.sharePct >= 20 ? "hot" : "cool"}">${esc(r.layer)} ${r.asianStore}/${r.total} 需亚超${
          r.dropped ? `，弃用 ${r.dropped}` : ""
        }</span>`
    )
    .join("");

  const rows = (list, cols) =>
    `<table class="tbl"><thead><tr>${cols
      .map((c) => `<th>${c}</th>`)
      .join("")}</tr></thead><tbody>${list}</tbody></table>`;

  return `
  <section class="card">
    <h2>出国厨房对照</h2>
    <p class="sub">${esc(o.sourcingPrinciple || "")}</p>
    <div class="chips" style="margin-bottom:10px">${dep}</div>

    <details class="week">
      <summary><div class="w-title">食材对照</div><span class="hint" style="font-size:11px">${o.ingredients.length} 项</span></summary>
      <div class="w-body">
        ${rows(
          o.ingredients
            .map(
              (x) => `<tr>
                <td class="name">${esc(x.name)}</td>
                <td>${esc(x.overseas)}${x.asianStore ? '<span class="tag hot">亚超</span>' : ""}
                  ${x.note ? `<div class="meta" style="font-size:11px;color:var(--muted)">${esc(x.note)}</div>` : ""}
                </td>
              </tr>`
            )
            .join(""),
          ["中文", "当地叫法 / 替代"]
        )}
      </div>
    </details>

    <details class="week">
      <summary><div class="w-title">调料对照</div><span class="hint" style="font-size:11px">${o.seasonings.length} 项</span></summary>
      <div class="w-body">
        ${rows(
          o.seasonings
            .map(
              (x) => `<tr>
                <td class="name">${esc(x.name)}</td>
                <td>${esc(x.overseas)}
                  ${x.conversion ? `<div class="meta" style="font-size:11px;color:var(--muted)">${esc(x.conversion)}</div>` : ""}
                  ${x.note ? `<div class="meta" style="font-size:11px;color:var(--muted)">${esc(x.note)}</div>` : ""}
                </td>
              </tr>`
            )
            .join(""),
          ["中文", "替代 / 换算"]
        )}
      </div>
    </details>

    <details class="week">
      <summary><div class="w-title">半成品</div><span class="hint" style="font-size:11px">${o.semiProducts.length} 项</span></summary>
      <div class="w-body">
        ${rows(
          o.semiProducts
            .map(
              (x) => `<tr>
                <td class="name">${esc(x.name)}</td>
                <td>${esc(x.overseas)}
                  ${x.note ? `<div class="meta" style="font-size:11px;color:var(--muted)">${esc(x.note)}</div>` : ""}
                </td>
              </tr>`
            )
            .join(""),
          ["中文", "对照"]
        )}
      </div>
    </details>

    ${
      o.constraints?.length
        ? `<details class="week">
             <summary><div class="w-title">灶具物理约束</div><span class="hint" style="font-size:11px">${o.constraints.length} 条</span></summary>
             <div class="w-body">
               ${o.constraints
                 .map(
                   (c) => `<div style="margin-bottom:10px">
                     <div class="w-title" style="font-size:13px">${esc(c.constraint)}</div>
                     <div style="font-size:12px;color:var(--muted)">影响：${esc(c.impact)}</div>
                     <div style="font-size:12px;color:var(--accent)">对策：${esc(c.mitigation)}</div>
                   </div>`
                 )
                 .join("")}
             </div>
           </details>`
        : ""
    }
  </section>`;
}

export function template(ctx) {
  if (ctx.busy.refs && !ctx.data.refs) {
    return `<section class="card"><h2>参考</h2>${skeleton(6)}</section>`;
  }
  const ref = ctx.data.refs;
  if (!ref) {
    return `<section class="card"><h2>参考</h2><p class="sub">加载中，若长时间无响应，确认后端已启动。</p></section>`;
  }
  return converterCard() + budgetCard(ref) + sodiumCard(ref) + ovenCard(ref) + overseasCard(ref);
}

export function onAction() {
  /* 本页没有动作按钮 */
}

export function onInput(el) {
  if (!el.id?.startsWith("cv-")) return;
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const val = (id) => document.getElementById(id)?.value.trim() || "";
    const params = {
      saltG: val("cv-salt"),
      oilMl: val("cv-oil"),
      kj: val("cv-kj"),
      celsius: val("cv-c"),
    };
    const out = document.getElementById("conv-out");
    if (!out) return;
    if (!Object.values(params).some(Boolean)) {
      out.innerHTML = convHint();
      return;
    }
    try {
      out.innerHTML = convResult(await api.convert(params));
    } catch (e) {
      toast(e.message, "err");
    }
  }, 220);
}
