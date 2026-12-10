import { clearDay, logMeal, patch, state } from "../store.js";
import { esc, skeleton, toast } from "../ui.js";

export const label = "今晚吃什么";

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
        <span class="hint">留空则按日额度倒推（约 701 kcal）</span>
      </div>
      <input id="kcal" type="number" inputmode="numeric" min="100" max="3000" step="10"
        placeholder="自动" value="${esc(state.kcal)}" data-bind="kcal" />
    </div>

    <div class="field">
      <div class="field-head">
        <label for="proteinMin">蛋白下限</label>
        <span class="val" id="val-proteinMin">${state.proteinMin} g</span>
      </div>
      <input id="proteinMin" type="range" min="20" max="45" step="5"
        value="${state.proteinMin}" data-bind="proteinMin" />
      <p class="sub fine">
        这是下限，不是目标。701 kcal 的一餐里 35 g 就到 20% 供能的上限了——再往上顶，
        蛋白会挤掉碳水，而蛋白食物也是钠与钱的大头。
      </p>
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
        <label>盐怎么放</label>
        <span class="hint">按菜量给，不按道</span>
      </div>
      <p class="sub fine">
        100 g 的碟子 0.2 g、220 g 的炒青菜 0.3 g——盐跟着菜量走，不按「每道 0.3 g」发。
        大盘菜照小碟的盐量会淡，淡了必补——补的那一撮不在账上。这一项不给调，改了就不是这道菜了。
      </p>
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

const fmt1 = (x) => (Number.isInteger(x) ? x : x.toFixed(1));

function barRow(title, part, unit) {
  // 宽度与「有没有超」都是后端算好的（day.*.barPct / .over）：这里只填数字。
  return `
    <div class="day-row">
      <span class="t">${title}</span>
      <span class="bar"><i style="width:${part.barPct}%" data-over="${part.over ? 1 : 0}"></i></span>
      <span class="n"><b>${part.pct}%</b><span>剩 ${fmt1(part.left)} ${unit}</span></span>
    </div>`;
}

/**
 * 今天这一层。判据按天定，只显示一餐的数字等于让用户自己心算另外两餐。
 * 三条都是后端算好的：前端只负责画宽度，不乘任何系数。
 *
 * 钠这一行是「已吃的每一餐 + 早餐 + 撒盐预留」相加。以前只算一餐，组第二餐时
 * 第一餐被覆盖，晚餐后仍显示午餐时的数——那不是一个「天」的账。
 */
function dayCard(day, energy) {
  const over = day.sodium.over || day.oil.over || day.kcal.over;
  const meals = day.sodium.meals.length
    ? day.sodium.meals.map((x, i) => `餐 ${i + 1} ${x}`).join(" + ")
    : "还没记正餐";
  // 两餐都记完时「下一餐最多 32 mg」没有意义——那不是给下一餐的额度，是余额。
  const nextCap =
    day.mealsLeft > 0
      ? `· 下一餐最多 <b>${day.sodium.nextMealCap} mg</b>`
      : "· 两餐都排完了，余额留着看，明天重新开始";
  return `
  <div class="day">
    <div class="row-between">
      <b>今天</b>
      <span class="hint">已排 ${day.mealCount} 餐 / 2 · 早餐 ${day.breakfastKcal} kcal · 水果 ${day.fruitKcal} kcal · 还剩 ${day.mealsLeft} 餐</span>
    </div>
    ${barRow("钠", day.sodium, "mg")}
    ${barRow("油", day.oil, "g")}
    ${barRow("热量", day.kcal, "kcal")}
    <p class="sub fine">
      钠 = ${esc(meals)} + 早餐 ${day.sodium.breakfast} + 预留 ${day.sodium.reserve} mg ${nextCap}
    </p>
    <p class="sub fine">
      蔬菜 ${day.veg.used} g（两餐 ${day.veg.range[0]}~${day.veg.range[1]} g）
      · 蛋白 ${day.protein.used} g，供能 ${day.protein.energyPct}%（上限 ${day.protein.limitEnergyPct}%）
      · 供能比 蛋 ${energy.proteinPct}% / 脂 ${energy.fatPct}% / 碳 ${energy.carbPct}%
    </p>
    ${
      over
        ? `<div class="note warn" style="margin-top:8px">已经超了某项日额度，下一餐按「下一餐最多」那一行倒推。</div>`
        : ""
    }
  </div>`;
}

/**
 * 这一周的账。`week` 是后端从最近七天的菜 id 重算出来的，前端只画。
 * 蛋那一行要说清楚：正餐不排蛋是账面结果（早餐 7 枚已用满周额度），
 * 不是「蛋不健康」——不说，用户会以为组餐器坏了。
 */
function weekCard(week) {
  if (!week) return "";
  const e = week.egg;
  const f = week.fish;
  const m = week.meat;
  const eggNote =
    e.mealG > 0
      ? `正餐另有 ${e.mealG} g 蛋，一周 ${e.usedG} g 已超 ${e.limitG} g 上限。`
      : `蛋的 ${e.approxCount} 枚按完整一周的每日早餐计（7 × 50 g），一周 ${e.usedG} g 用满 ${e.limitG} g 上限，正餐因此不排蛋；与记录了几天无关。`;
  return `
  <div class="week">
    <div class="row-between">
      <b>这一周</b>
      <span class="hint">最近 ${week.daysRecorded} 天有记录 · 蛋按完整一周基线计</span>
    </div>
    <div class="week-grid">
      <div><span>蛋</span><b>${e.approxCount} 枚</b><small>早餐 ${e.breakfastG} g + 正餐 ${e.mealG} g / ${e.limitG} g</small></div>
      <div><span>鱼虾</span><b>${f.times} 次</b><small>至少 ${f.minTimes} 次 · ${
        f.met ? "已够" : `还差 ${f.shortTimes} 次`
      }</small></div>
      <div><span>畜禽肉</span><b>${m.usedG} g</b><small>上限 ${m.limitG} g · 剩 ${m.leftG} g</small></div>
    </div>
    <p class="sub fine">
      ${eggNote} 周账只翻最近 7 天，跨天不会把记录清掉；清今天只减今天。
    </p>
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
    return `<section class="card"><h2>这一餐</h2><p class="sub">点「组一餐」，会按单餐钠、蛋白下限与用时筛选，再挑热量最接近目标的。</p><div class="empty">还没有结果</div></section>`;
  }

  if (r.ok === false) {
    return `
    <section class="card">
      <h2>凑不出一餐</h2>
      <div class="note warn">${esc(r.reason)}</div>
      <p class="sub" style="margin-top:12px">建议顺序：放宽用时 → 补冰箱缺的那一格 → 清掉「今天已记」里多余的那餐。钠与盐密度是这几道菜的性质，别先动它们。</p>
    </section>`;
  }

  const t = r.totals;
  const dev = r.derived.kcalDeviationPct;
  const semiNote = r.semi.length
    ? `<div class="note">${esc(r.semi.join("、"))} 的钠与热量按包装标示估（表里的 ≈ 就是这个意思），品牌间可达 2 倍。以实物标签为准，半份上桌就折半。</div>`
    : "";
  // 开了半成品却没选上：不是开关坏了，是这些品项一份就超过一餐的钠上限。
  // 不说清楚，用户只会反复点那个勾选框。区间与前三道都由后端给，这里只印。
  const semiBlocked = r.semiBlocked?.count
    ? `<div class="note">库里 ${r.semiBlocked.count} 道半成品单独就超过一餐钠上限（${
        r.semiBlocked.minMg
      }~${r.semiBlocked.maxMg} mg，含 ${esc(
        r.semiBlocked.names.join("、")
      )} 等），所以这次没用上——是那些品项放不进 5 g 盐/天，不是组合问题。</div>`
    : "";

  return `
  <section class="card receipt">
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
    ${weekCard(r.week)}

    <div class="judge">${esc(r.judge)}</div>
    ${r.note ? `<div class="note">${esc(r.note)}</div>` : ""}
    ${semiNote}
    ${semiBlocked}

    <div class="actions">
      <button class="btn primary" data-act="log-meal" ${state.todayMeals.length >= 2 ? "disabled" : ""}>${
        state.todayMeals.length >= 2 ? "今天记满了" : "我吃了，记下这一餐"
      }</button>
      <button class="btn" data-act="to-purchase">把这餐加进采购</button>
      <button class="btn ghost" data-act="copy-meal">复制成文本</button>
      ${
        state.todayMeals.length
          ? `<button class="btn ghost" data-act="clear-day">清空今天</button>`
          : ""
      }
    </div>
    <p class="sub limits">
      偏差 ${dev > 0 ? "+" : ""}${dev}% · 这一餐可用钠 ${r.limits.sodiumMealCap} mg（一餐上限 ${r.limits.sodiumMealCapFull}）· 
      盐密度 ${r.limits.saltDensityPct}% · 蔬菜目标 ${r.limits.vegRange[0]}~${r.limits.vegRange[1]} g · 
      蛋白下限 ${r.limits.proteinMin} g。同样的条件只会得到同一组菜，想换就改条件。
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
      proteinMin: 30,
      minutes: 25,
      kcal: "",
      allowSemi: false,
      have: [],
    });
    ctx.render();
    return;
  }
  if (act === "log-meal") {
    const r = ctx.data.today;
    if (!r || !r.ok || state.todayMeals.length >= 2) return;
    // 只记 id：营养由后端重算，账不能由客户端决定。今天与周账一起写。
    logMeal(r.dishes.map((d) => d.id));
    if (state.todayMeals.length >= 2) {
      // 两餐都记满了，今天没有空位。这时再组一餐会被后端拒（「再组就是第三顿」），
      // 结果卡片会变成错误提示，把刚记下的那一餐连同数字一起盖掉。记满就只重绘。
      toast("今天两餐都记下了，明天重新开始");
      ctx.render();
      return;
    }
    toast("已记下，按今天剩下的额度重算下一餐");
    ctx.compose();
    return;
  }
  if (act === "clear-day") {
    clearDay();
    toast("今天清空了，前几天还在周账里");
    ctx.compose();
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
