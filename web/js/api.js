/**
 * 接口封装。所有业务数字都由后端给出，这里不做任何换算或聚合。
 *
 * 后端地址来自 config.js 的 `window.__API_BASE__`：空串表示同源；
 * 前端独立托管时填后端地址。去掉尾部斜杠，拼路径时不会出现 `//`。
 */

const API_BASE = String(window.__API_BASE__ ?? "").replace(/\/+$/, "");

async function call(path, { body, params } = {}) {
  let url = API_BASE + path;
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

// 只列界面真会调用的端点：多一个没人用的封装，就多一处「改了没接上」的坑。
export const api = {
  catalog: () => call("/api/catalog"),
  reference: () => call("/api/reference"),
  compose: (body) => call("/api/compose", { body }),
  basket: (body) => call("/api/basket", { body }),
  shelfWeek: (body) => call("/api/shelf-week", { body }),
  shelfSplit: (body) => call("/api/shelf-split", { body }),
  place: (params) => call("/api/place", { params }),
  fruit: (params) => call("/api/fruit", { params }),
  convert: (params) => call("/api/convert", { params }),
};
