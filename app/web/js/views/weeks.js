import { patch, state } from "../store.js";
import { esc } from "../ui.js";

export const id = "weeks";
export const label = "周计划";

const CHECK_LABEL = {
  sodiumWithinBudget: "单菜钠未超",
  semiAllowed: "半成品合规",
};

function statsBlock(stats) {
  if (!stats) return "";
  const rows = [
    ["菜数", `${stats.dishes}（主 ${stats.main} / 副 ${stats.side} / 主食 ${stats.staple}）`],
    ["份数", stats.servings],
    ["每份热量", `${stats.kcalAvg} kcal`],
    ["每份蛋白", `${stats.proteinAvg} g`],
    ["每份钠", `${stats.sodiumAvg} mg`],
    ["弱主菜", `${stats.weakMains} 道`],
  ];
  return `<h4>本周统计</h4><dl class="kv">${rows
    .map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`)
    .join("")}</dl>`;
}

function checksBlock(checks) {
  if (!checks) return "";
  const tags = Object.entries(checks).map(([k, v]) => {
    if (k === "weakMains") return "";
    const ok = v === true;
    const text = CHECK_LABEL[k] || k;
    return `<span class="tag ${ok ? "cool" : "hot"}">${esc(text)}${ok ? "" : " · 未过"}</span>`;
  });
  const weak = checks.weakMains
    ? `<span class="tag ${checks.weakMains > 12 ? "hot" : ""}">弱主菜 ${checks.weakMains} 道</span>`
    : "";
  return `<div class="chips" style="margin-top:10px">${tags.join("")}${weak}</div>`;
}

function weekBlock(ctx, w, open) {
  const names = (w.recipes || [])
    .map((rid) => ctx.recipeMap[rid]?.name || rid)
    .map((n) => `<li>${esc(n)}</li>`)
    .join("");

  const diag = (w.diagnostics || [])
    .map(
      (d) => `<tr>
        <td class="name">${esc(d.symptom)}</td>
        <td>${esc(d.cause)}</td>
        <td>${esc(d.fix)}</td>
      </tr>`
    )
    .join("");

  return `
  <details class="week" ${open ? "open" : ""}>
    <summary>
      <div>
        <div class="w-title">${esc(w.theme)}</div>
        <div class="w-no">第 ${w.week} 周 · ${(w.recipes || []).length} 道菜 · ${w.purchase.items} 项采购</div>
      </div>
      <span class="chev" aria-hidden="true">
        <svg width="12" height="12" viewBox="0 0 12 12">
          <path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor"
            stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </span>
    </summary>
    <div class="w-body">
      ${
        w.skills?.length
          ? `<h4>这一周练什么</h4><div class="chips">${w.skills
              .map((s) => `<span class="chip plain">${esc(s)}</span>`)
              .join("")}</div>`
          : ""
      }

      ${names ? `<h4>练习集</h4><ul>${names}</ul>` : ""}

      ${w.acceptance ? `<h4>验收标准</h4><p style="margin:6px 0 0;font-size:12.5px">${esc(w.acceptance)}</p>` : ""}

      ${
        diag
          ? `<h4>做砸了先看这里</h4>
             <table class="tbl" style="margin-top:6px">
               <thead><tr><th>症状</th><th>原因</th><th>改法</th></tr></thead>
               <tbody>${diag}</tbody>
             </table>`
          : ""
      }

      ${statsBlock(w.stats)}
      ${checksBlock(w.checks)}

      <div class="actions">
        <button class="btn small" data-act="use-week" data-week="${w.week}">用这周去采购</button>
      </div>
    </div>
  </details>`;
}

export function template(ctx) {
  return `
  <section class="card">
    <h2>九周练习</h2>
    <p class="sub">周表不是菜单。每天吃什么由「今晚吃什么」当天现组；这里只说明这周练哪几道、验收什么、做砸了怎么改。</p>
    <div class="note" style="border-color:var(--line-strong);background:var(--surface-2);color:var(--ink-2)">
      第 0 周是准备周：先分装、定量取盐、冰箱分区，再谈菜。
    </div>
  </section>
  <section class="card">
    ${ctx.catalog.weeks.map((w, i) => weekBlock(ctx, w, i === 0)).join("")}
  </section>`;
}

export function onAction(act, el, ctx) {
  if (act !== "use-week") return;
  const week = Number(el.dataset.week);
  patch({ week, shopMode: "week", tab: "shop" });
  ctx.go("shop");
}
