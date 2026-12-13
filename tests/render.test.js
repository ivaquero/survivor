/** 视图层快照测试：`template(ctx)` 是纯函数，输出逐字节对齐基线。
 *
 *     node --test tests/render.test.js                     # 校验
 *     set RENDER_UPDATE=1 && node --test tests/render.test.js   # 重录基线
 *
 * 重录走环境变量而不是命令行参数：`node --test <file> --update` 里的 `--update`
 * 不会进被运行脚本的 `process.argv`，用它当开关会得到一个「静默没生效」的假成功。
 *
 * 为什么要有这个文件：Python 侧有 `golden.py` 守 15 个响应，但三个视图共 1400 行
 * 模板没有任何护栏——`refs.js` 的 `table()` 与四张手写 `<table>` 并存、格式化器写
 * 两遍这类重复，改错了在 CI 里全是绿的，只有人打开浏览器才会发现。
 *
 * 夹具直接复用 `tests/golden/*.json`，即后端真实响应，不手写假数据：假夹具只会
 * 测到我以为的形状，测不到后端实际给出来的形状（`ctx.data.shop` 是四个接口
 * 合并出来的对象，见 `main.js:loadShop()`，手写时最容易在这里走形）。
 */

import assert from "node:assert/strict";
import { readFileSync, existsSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const HERE = dirname(fileURLToPath(import.meta.url));
const GOLDEN = join(HERE, "golden");
const RENDER = join(GOLDEN, "render");
const UPDATE = Boolean(process.env.RENDER_UPDATE);

// api.js 在模块顶层读 window.__API_BASE__，Node 里没有 window，先补最小桩。
// 只补到「模块能加载」为止：视图模板不该依赖任何真实 DOM，一旦依赖就说明职责漏了。
globalThis.window = { __API_BASE__: "", scrollTo() {} };

function load(name) {
  return JSON.parse(readFileSync(join(GOLDEN, name), "utf8"));
}

const catalog = load("catalog.json");
const recipeMap = Object.fromEntries(catalog.recipes.map((r) => [r.id, r]));

/** 与 main.js 的 ctx 同构；data 的四个槽位分别来自各 tab 的真实响应。 */
function makeCtx({ tab = "today", local = null, localError = "" } = {}) {
  return {
    state: {
      tab,
      month: 7,
      channel: "hemaxian",
      shopMode: "baseline",
      dishes: [],
      todayMeals: [],
      weekLog: {},
      proteinMin: 30,
      minutes: 45,
      locationOverride: "",
      weatherOverride: "",
    },
    catalog,
    recipeMap,
    local,
    localError,
    data: {
      today: load("compose_default.json"),
      shop: {
        inputs: { month: 7, channel: "hemaxian", baseline: true },
        basket: load("basket_summer.json"),
        shelf: load("shelf_week.json"),
        split: load("shelf_split.json"),
        fruit: load("fruit_july.json"),
        error: "",
      },
      refs: load("reference.json"),
    },
    busy: { today: false, shop: false, refs: false, local: false },
    render() {},
    go() {},
    compose() {},
    loadShop() {},
    retryLocal() {},
  };
}

const views = {
  today: () => import("../web/js/views/today.js"),
  shop: () => import("../web/js/views/shop.js"),
  refs: () => import("../web/js/views/refs.js"),
};

/** 快照：首次或 --update 时落盘，其余时候逐字节比对。 */
function snapshot(label, html) {
  const file = join(RENDER, `${label}.html`);
  if (UPDATE) {
    mkdirSync(RENDER, { recursive: true });
    writeFileSync(file, html, "utf8");
    return;
  }
  assert.ok(existsSync(file), `缺基线 ${file}：先跑 node --test tests/render.test.js --update`);
  assert.equal(html, readFileSync(file, "utf8"), `渲染结果与基线不一致：${label}`);
}

for (const [name, get] of Object.entries(views)) {
  test(`${name} 渲染快照`, async () => {
    const mod = await get();
    snapshot(name, mod.template(makeCtx({ tab: name })));
  });
}

// shop 在「有定位」与「没定位」两条分支上出完全不同的界面，各留一份基线。
test("shop 渲染快照（已定位）", async () => {
  const mod = await views.shop();
  snapshot(
    "shop_located",
    mod.template(makeCtx({ tab: "shop", local: { city: "郑州", tier: "tier2", weather: "heat" } }))
  );
});

test("shop 渲染快照（定位失败）", async () => {
  const mod = await views.shop();
  snapshot("shop_error", mod.template(makeCtx({ tab: "shop", localError: "用户拒绝了定位" })));
});

/* ---------------------------------------------------------------- 结构不变式 */

test("输出不含未定义值", async () => {
  for (const [name, get] of Object.entries(views)) {
    const mod = await get();
    const html = mod.template(makeCtx({ tab: name }));
    for (const bad of ["undefined", "NaN", "[object Object]"]) {
      assert.ok(!html.includes(bad), `${name} 的输出里漏出了 ${bad}`);
    }
  }
});

test("表格的表头列数与每行列数一致", async () => {
  // 合并 table() 与四张手写表格时，这条是真正会咬人的检查：少一个 </th> 或多
  // 一列 <td> 在浏览器里只是歪一下，在 diff 里完全看不出来。
  for (const [name, get] of Object.entries(views)) {
    const mod = await get();
    const html = mod.template(makeCtx({ tab: name }));
    const tables = html.match(/<table class="tbl">[\s\S]*?<\/table>/g) || [];
    for (const [i, t] of tables.entries()) {
      const headCells = (t.match(/<th\b[^>]*>/g) || []).length;
      assert.ok(headCells > 0, `${name} 第 ${i + 1} 张表没有表头`);
      const sections = t.split(/<\/thead>/);
      assert.equal(sections.length, 2, `${name} 第 ${i + 1} 张表的 thead 结构不对`);
      for (const body of sections[1].matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)) {
        const cols = (body[1].match(/<td\b[^>]*>/g) || []).length;
        assert.equal(cols, headCells, `${name} 第 ${i + 1} 张表列数与表头不符`);
      }
    }
  }
});

test("HTML 转义确实生效", async () => {
  const mod = await views.refs();
  const evil = makeCtx({ tab: "refs" });
  evil.data.refs = {
    ...evil.data.refs,
    // 菜名是后端数据里唯一会被印进表格里、又可能带尖括号的字段
    sodiumRank: evil.data.refs.sodiumRank.map((d) => ({
      ...d,
      name: "<img src=x onerror=alert(1)>",
    })),
  };
  const html = mod.template(evil);
  assert.ok(!html.includes("<img src=x"), "菜名没转义，能注入标签");
  assert.ok(html.includes("&lt;img"), "转义后应留下实体");
});
