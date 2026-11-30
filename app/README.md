# app —— 一人食排餐的独立软件外壳

把 `meal-planner/`（规则 + 数据 + 脚本）包成一个网页应用：手机可用、可分享链接、
团队各自打开就用。**规则与数字仍然只在 `meal-planner/` 里**，这里只是外壳。

## 本地跑

```bash
python app/server/app.py          # 默认 8000
PORT=8123 python app/server/app.py
```

打开 `http://localhost:8000`。零第三方依赖，标准库 `http.server` 直接起。

## 结构

```text
app/
├── server/
│   ├── api.py      # 把 scripts/ 的函数包成 JSON；只做校验、异常翻译、字段裁剪
│   ├── local.py    # 坐标 → 城市 / 月份 / 天气事件 / 价格档（外部两个免费接口）
│   └── app.py      # 路由 + 静态资源，单端口
└── web/
    ├── index.html
    ├── app.css
    └── js/
        ├── api.js     # fetch 封装
        ├── local.js   # 只负责拿坐标：浏览器定位 → IP 定位 → 放弃
        ├── store.js   # localStorage：只存条件，不存算出来的数字
        ├── ui.js      # 格式化
        ├── main.js    # 路由、事件委托、数据加载
        └── views/     # 今晚吃什么 / 采购 / 参考
```

## 一条硬约束：前端零计算

界面不乘系数、不折算盐钠、不聚合采购量。热量、蛋白、钠、金额、包装单元数、
条形宽度、百分比全部由 `api.py` 从 `scripts/` 取来后直接返回，前端只做格式化。
破这条，就会出现「网页一份数、脚本一份数」，等于把 `selfcheck.py` 白做。

## 定位与天气：为什么放在服务端

浏览器只提供坐标（`navigator.geolocation`，被拒就退回 `ipwho.is` 的 IP 粗定位）。
往后三件事全在 `server/local.py` 做，前端只显示结果：

1. 坐标 → 城市：BigDataCloud 反向地理编码（`localityLanguage=zh-Hans`）。
2. 坐标 → 未来三天预报：Open-Meteo（`wind_speed_unit=ms`，不然 8 级风会被读成台风）。
3. 预报 → 三种天气事件：判据抄自 `data/market.json` 的 `weather[].trigger`
   （≥35 ℃ 连三天 = 高温，≤0 ℃ 或降雪 = 寒潮，24 h ≥50 mm / 阵风 ≥10 级 / 雷暴 = 暴雨），
   优先级 暴雨 > 寒潮 > 高温，因为叶菜涨幅由暴雨主导。

月份取预报首日的当地日期，不取服务器时钟——跨时区、跨零点时季节系数才对得上。
同一格点 30 分钟内复用结果；`?refresh=1` 强制重取。两个外部接口都不需要 key，
失败就返回 502，页面退回「未定位 + 手动指定」，报价照算，只是少了天气溢价。

代价：**服务端要能出网**。部署环境封了外网也不影响算价，只影响自动定位。

## 改数据的正确顺序

数据是产物，不是源。改 `scripts/gen.py` 里的内联表，然后：

```bash
cd meal-planner
python scripts/gen.py
python scripts/build_plan.py
python scripts/selfcheck.py        # 七段全绿才发布
```

改完 `selfcheck` 通过，网页刷新即生效——`api.py` 每次请求都重新读 `data/`，
没有中间缓存，也不需要构建。

## 发布

发布目录取仓库根（`survivor/`），启动命令：

```bash
python app/server/app.py
```

服务监听 `PORT`、绑定 `0.0.0.0`，只用一个端口同时供页面与接口。
沙箱没有数据库，本项目也不需要——所有偏好存在浏览器 `localStorage`。

## 边界

- 不做登录：团队共用一条链接，各人各存自己的条件。
- 不接实时菜价：价格按「系数 × 季节 × 天气」推，菜价靠 `market.json` 回填。
- 天气只取「事件类型」，不取逐时数据：采购价要的是「这几天叶菜贵不贵」，不是穿衣建议。
- 坐标不落库：只用来查天气，服务端内存缓存 30 分钟后自然过期。
- 不生成菜谱：库里有 45 道菜，没有就说没有，不按印象编。
- 没有周计划/练习集：九周课程是技能里的教学内容，不是产品功能；采购只按
  「每周固定周转 ∪ 自选菜」算。
