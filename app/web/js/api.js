/**
 * 接口封装。所有业务数字都由后端给出，这里不做任何换算或聚合。
 */

async function call(path, { body, params } = {}) {
  let url = path;
  if (params) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== "") qs.set(k, v);
    }
    const s = qs.toString();
    if (s) url += "?" + s;
  }

  let res;
  try {
    res = await fetch(url, {
      method: body ? "POST" : "GET",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("连不上服务：确认后端已启动，或网络是否可用");
  }

  let data;
  try {
    data = await res.json();
  } catch {
    throw new Error(`服务返回了非 JSON（HTTP ${res.status}）`);
  }

  if (!res.ok || data.ok === false) {
    throw new Error(data.error || data.reason || `HTTP ${res.status}`);
  }
  return data;
}

export const api = {
  health: () => call("/api/health"),
  catalog: () => call("/api/catalog"),
  reference: () => call("/api/reference"),
  compose: (body) => call("/api/compose", { body }),
  query: (body) => call("/api/query", { body }),
  basket: (body) => call("/api/basket", { body }),
  shelfWeek: (body) => call("/api/shelf-week", { body }),
  shelfSplit: (body) => call("/api/shelf-split", { body }),
  local: (params) => call("/api/local", { params }),
  fruit: (params) => call("/api/fruit", { params }),
  fruitPick: (params) => call("/api/fruit-pick", { params }),
  quote: (params) => call("/api/price-quote", { params }),
  rank: (params) => call("/api/price-rank", { params }),
  convert: (params) => call("/api/convert", { params }),
};
