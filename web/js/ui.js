/** 展示层小工具：转义、金额区间格式化、提示条。只做格式化，不做算术。 */

export function esc(s) {
  return String(s ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );
}

function trim(n) {
  const v = Math.round(n * 10) / 10;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

/** 后端给的区间一律是 [下界, 上界]，两端相等就只印一个数。 */
export function money(range) {
  if (!range) return "—";
  const [lo, hi] = range;
  return lo === hi ? `¥${trim(lo)}` : `¥${trim(lo)} – ${trim(hi)}`;
}

export function money1(n) {
  return `¥${trim(n)}`;
}

export function pair(range, unit = "") {
  if (!range) return "—";
  const [lo, hi] = range;
  return lo === hi ? `${trim(lo)}${unit}` : `${trim(lo)}–${trim(hi)}${unit}`;
}

let toastTimer = null;
export function toast(msg, kind = "info") {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.dataset.kind = kind;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(
    () => {
      el.hidden = true;
    },
    kind === "err" ? 4200 : 2400
  );
}

export function skeleton(lines = 4) {
  return `<div class="skeleton">${Array.from(
    { length: lines },
    (_, i) => `<i style="width:${[92, 78, 86, 64, 74][i % 5]}%"></i>`
  ).join("")}</div>`;
}

export function empty(text) {
  return `<div class="empty">${esc(text)}</div>`;
}

/** 处理时限标签：按紧迫度上色，颜色即优先级。 */
export function urgencyTag(action) {
  if (!action) return "";
  const hot = /今明|马上|尽快/.test(action);
  const cool = /照常|常温|冷冻/.test(action);
  return `<span class="tag ${hot ? "hot" : cool ? "cool" : ""}">${esc(action)}</span>`;
}
