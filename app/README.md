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
│   └── app.py      # 路由 + 静态资源，单端口
└── web/
    ├── index.html
    ├── app.css
    └── js/
        ├── api.js     # fetch 封装
        ├── store.js   # localStorage：只存条件，不存算出来的数字
        ├── ui.js      # 格式化
        ├── main.js    # 路由、事件委托、数据加载
        └── views/     # 今晚吃什么 / 采购 / 周计划 / 参考
```

## 一条硬约束：前端零计算

界面不乘系数、不折算盐钠、不聚合采购量。热量、蛋白、钠、金额、包装单元数、
条形宽度、百分比全部由 `api.py` 从 `scripts/` 取来后直接返回，前端只做格式化。
破这条，就会出现「网页一份数、脚本一份数」，等于把 `selfcheck.py` 白做。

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
- 不接实时菜价与天气：价格按「系数 × 事件类型」推，天气不报就是 1.0。
- 不生成菜谱：库里有 45 道菜，没有就说没有，不按印象编。
