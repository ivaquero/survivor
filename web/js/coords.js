/**
 * 拿坐标。只做这一件事：城市、月份、天气、价格档全由服务端反查，
 * 前端不判断「几度算高温」——那套门槛在 data/market.json 里。
 *
 * 两条路，按可靠性排序：
 *   1. 浏览器定位：准到街区，要用户授权，只有 https 或 localhost 才有。
 *   2. IP 定位：粗到城市，不弹授权，被墙或超时就放弃。
 *
 * 都失败就返回 null，采购页退回「未定位 + 手动指定」，不阻断算价。
 */

const CACHE_KEY = "meal-planner/coords";
const TTL = 6 * 60 * 60 * 1000; // 人不会半小时换城市，坐标留 6 小时
const GPS_MS = 5000;
const IP_MS = 3500;

function readCache() {
  try {
    const c = JSON.parse(localStorage.getItem(CACHE_KEY) || "null");
    return c && Date.now() - c.at < TTL ? c : null;
  } catch {
    return null;
  }
}

function writeCache(c) {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify({ ...c, at: Date.now() }));
  } catch {
    /* 隐私模式下不持久化，本次仍然可用 */
  }
}

function byGps() {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve(null);
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lon: p.coords.longitude, source: "gps" }),
      () => resolve(null), // 拒绝授权 / 超时都当没有
      { timeout: GPS_MS, maximumAge: 10 * 60 * 1000, enableHighAccuracy: false }
    );
  });
}

async function byIp() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), IP_MS);
  try {
    const res = await fetch("https://ipwho.is/", { signal: ctrl.signal });
    const d = await res.json();
    if (!d.success || !d.latitude) return null;
    return { lat: d.latitude, lon: d.longitude, source: "ip" };
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * @param {boolean} force 重新定位时跳过缓存
 * @returns {Promise<{lat:number, lon:number, source:string}|null>}
 */
export async function coords(force = false) {
  if (!force) {
    const c = readCache();
    if (c) return c;
  }
  const got = (await byGps()) || (await byIp());
  if (got) writeCache(got);
  return got;
}
