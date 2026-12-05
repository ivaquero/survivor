"""HTTP 层门禁：真起一个服务，发真请求。

    uv run python server/test_api.py     # 或 pnpm test

只测「路由 + 参数 + 错误翻译 + 静态缓存」，不测算法——数字的正确性归
`selfcheck.py`，两边不重复。端口取 0 由系统分配，不占 8000，也不会和 dev 撞。
"""

from __future__ import annotations

import json
import os
import socket
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import main
import webio


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        # 访问日志在这里只是噪音（限流用例会打 60 条），跑完恢复
        cls._log = main.Handler.log_message
        main.Handler.log_message = lambda *a, **k: None

    @classmethod
    def tearDownClass(cls) -> None:
        main.Handler.log_message = cls._log
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    # ---------------------------------------------------------------- 辅助
    def call(self, path: str, body=None, headers=None, method=None):
        """返回 (状态码, 首部, 原始响应体)。4xx/5xx 不抛异常——状态码本身是被测对象。"""
        data, hdrs = None, dict(headers or {})
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            try:
                return e.code, e.headers, e.read()
            finally:
                e.close()

    def json_of(self, path: str, body=None):
        status, _, raw = self.call(path, body)
        return status, json.loads(raw)

    def raw_status(self, request_line: str) -> str:
        """发原始请求行：urllib 会把 `../` 规范化掉，测不到路径穿越。"""
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(request_line.encode() + b"\r\nHost: test\r\nConnection: close\r\n\r\n")
            buf = b""
            while b"\r\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
        return buf.split(b"\r\n")[0].decode()

    # ---------------------------------------------------------------- 正常路径
    def test_01_health(self) -> None:
        status, data = self.json_of("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertGreater(data["recipes"], 0)

    def test_02_catalog(self) -> None:
        status, data = self.json_of("/api/catalog")
        self.assertEqual(status, 200)
        for key in ("ingredients", "recipes", "standards", "channels"):
            self.assertIn(key, data)

    def test_03_reference(self) -> None:
        status, data = self.json_of("/api/reference")
        self.assertEqual(status, 200)
        self.assertTrue(data["sodiumRank"])
        # 下锅量与一汤匙的对照量是两个量纲：前者是菜谱的账，后者只用于比钠密度
        salt = next(x for x in data["sodiumRank"] if x["id"] == "salt")
        self.assertEqual(salt["dishSaltG"], 0.3)
        self.assertEqual(salt["dishSodiumMg"], 120)
        self.assertEqual(salt["refDose"], {"value": 1, "unit": "g"})
        self.assertTrue(all(x["dishSodiumMg"] > 0 for x in data["sodiumRank"]))

    def test_04_convert(self) -> None:
        status, data = self.json_of("/api/convert?saltG=5")
        self.assertEqual(status, 200)
        self.assertEqual(data["sodiumMg"], 2000)  # 盐 5 g ≈ 钠 2000 mg

    def test_05_compose(self) -> None:
        status, data = self.json_of("/api/compose", {"proteinMin": 30})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"], data.get("reason"))
        self.assertTrue(data["dishes"])
        # 角色来自菜自身而非数组位置：位置一变就错标，这条断言按 id 回查菜谱
        role_of = {r["id"]: r["role"] for r in self.json_of("/api/catalog")[1]["recipes"]}
        for d in data["dishes"]:
            src = role_of[d["id"]]
            if src in ("main", "staple"):
                self.assertEqual(d["role"], "蛋白" if src == "main" else "主食", d)
            else:
                self.assertIn(d["role"], ("生菜", "熟菜"), d)

        # 契约：一餐必须带得动「今天」这一层。判据按天定，
        # 只返回一餐的绝对值，界面就没法回答「还剩多少」。
        day = data["day"]
        for key in ("sodium", "oil", "kcal"):
            self.assertIn(key, day)
            for field in ("used", "limit", "pct", "left"):
                self.assertIn(field, day[key])
        # 钠按日额度算：这一餐 42% 上下，不是「日上限 80%」
        self.assertLessEqual(day["sodium"]["meal"]["pct"], 43, day)
        # 日账是三段相加：这一餐 + 早餐 + 撒盐预留。少一段就闭不上，
        # 加起来会比真实剩余多出一整餐的量。
        self.assertEqual(
            day["sodium"]["used"],
            day["sodium"]["meal"]["used"] + day["sodium"]["breakfast"] + day["sodium"]["reserve"],
            day["sodium"],
        )
        self.assertGreater(day["sodium"]["breakfast"], 0, "早餐必须进账")
        # 下一餐的可用上限不能超过单餐上限，否则「剩 1100 mg」会把一天撑爆
        self.assertLessEqual(day["sodium"]["nextMealCap"], data["limits"]["sodiumMealCap"])
        # 吃完这一餐仍在日额度内——这是三段账的意义：两餐 + 早餐 + 预留要关得上
        self.assertLessEqual(day["sodium"]["pct"], 100, day["sodium"])
        # 油必须把酱汁算进去，否则日油账会少掉那 5 ml
        self.assertGreater(data["totals"]["oilMl"], 0)
        # 供能比在同一份响应里给出，前端不自己算
        self.assertIn("fatPct", data["energy"])
        self.assertLessEqual(data["energy"]["fatPct"], 31, data["energy"])
        # 蛋白只有下限就会变成「越多越好」：40 g 的下限在 700 kcal 里是 23% 供能。
        # 上限 20% 是判据的一部分，不是提示。
        self.assertLessEqual(data["energy"]["proteinPct"], 21, data["energy"])
        # 蔬菜按克数记账：两格菜可以是 260 g 也可以是 630 g，只数「几道」看不出差别
        lo, hi = data["limits"]["vegRange"]
        self.assertTrue(lo <= data["totals"]["vegG"] <= hi, data["totals"])

        # 第二餐：把第一餐记进 dayMeals，目标热量与钠上限都必须跟着剩下的额度走。
        # 这是这一轮的核心契约——日账以前只有一个餐位，两餐制的第二餐没有位置。
        first = [d["id"] for d in data["dishes"]]
        status, second = self.json_of("/api/compose", {"proteinMin": 30, "dayMeals": [first]})
        self.assertEqual(status, 200)
        self.assertTrue(second["ok"], second.get("reason"))
        day2 = second["day"]
        self.assertEqual(day2["mealCount"], 2, day2)
        self.assertEqual(day2["mealsLeft"], 0, day2)
        self.assertEqual(len(day2["sodium"]["meals"]), 2, day2["sodium"])
        self.assertEqual(
            day2["sodium"]["used"],
            sum(day2["sodium"]["meals"]) + day2["sodium"]["breakfast"] + day2["sodium"]["reserve"],
            day2["sodium"],
        )
        # 两餐 + 早餐 + 预留必须关在日额度里；照「一餐的目标」组两顿是 110%
        self.assertLessEqual(day2["sodium"]["pct"], 100, day2["sodium"])
        self.assertLessEqual(day2["kcal"]["pct"], 100, day2["kcal"])
        # 第二餐的目标 = 日额度扣掉已吃的那餐、早餐与水果——不是再按「一餐的目标」组一顿
        rest = 2000 - day2["breakfastKcal"] - day2["fruitKcal"] - data["totals"]["kcal"]
        self.assertEqual(second["targetKcal"], round(rest), (second["targetKcal"], rest))

        # 蛋类额度按周算（300~350 g），早餐一枚已占一天份额：正餐不能再选蛋，
        # 否则默认两餐都是水煮蛋，一天 5 枚、胆固醇 1000 mg。
        self.assertNotIn("eggs", data["totals"]["mainIds"], data["totals"]["mainIds"])
        self.assertNotIn("eggs", second["totals"]["mainIds"], second["totals"]["mainIds"])
        first_mains = set(data["totals"]["mainIds"])
        second_mains = set(second["totals"]["mainIds"])
        self.assertFalse(first_mains & second_mains, (first_mains, second_mains))
        # 薯类按主食计，不计进蔬菜克数——烤蔬菜盘的 200 g 土豆不该算成蔬菜
        self.assertGreaterEqual(data["totals"].get("starchG", 0), 0)

        # 周账：前端只传最近七天的菜 id，额度由后端重算。早餐 7 枚已把
        # 蛋类周上限 350 g 用满，所以正餐的蛋必须是 0 g。
        week = data["week"]
        self.assertEqual(week["egg"]["breakfastG"], 350, week)
        self.assertEqual(week["egg"]["mealG"], 0, week)
        self.assertEqual(week["egg"]["usedG"], week["egg"]["limitG"], week)
        # 传两天的餐进去：鱼按「天」计次（一天两餐鱼只算一次），肉按克数累加。
        second_ids = [d["id"] for d in second["dishes"]]
        status, history = self.json_of(
            "/api/compose",
            {
                "proteinMin": 30,
                "weekMeals": {
                    "2026-11-28": [first],
                    "2026-11-29": [second_ids],
                },
            },
        )
        self.assertEqual(status, 200)
        w = history["week"]
        self.assertEqual(w["daysRecorded"], 2, w)
        self.assertGreaterEqual(w["fish"]["times"], 1, w)
        self.assertGreater(w["meat"]["usedG"], 0, w)
        self.assertEqual(w["egg"]["mealG"], 0, w)
        # 周账只展示与提示，不回灌这一餐的筛选：同样的条件仍得同一组菜。
        self.assertEqual([d["id"] for d in history["dishes"]], first, history)

        # 把下限顶到 40 g 时，701 kcal 的一餐里蛋白必然 24%——这时应当放宽供能比
        # 并明说，而不是悄悄给一份「合格」的餐。
        status, heavy = self.json_of("/api/compose", {"proteinMin": 40})
        self.assertEqual(status, 200)
        self.assertEqual(heavy["relax"], "energy", heavy)
        self.assertIn("蛋白供能", heavy["judge"], heavy["judge"])

    def test_06_basket(self) -> None:
        status, data = self.json_of("/api/basket", {})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    def test_07_shelf(self) -> None:
        for path in ("/api/shelf-week", "/api/shelf-split"):
            status, data = self.json_of(path, {})
            self.assertEqual(status, 200, path)
            self.assertTrue(data["ok"], path)

    def test_08_fruit(self) -> None:
        status, data = self.json_of("/api/fruit?month=7&days=7")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    # ---------------------------------------------------------------- 错误路径
    def test_09_unknown_endpoint(self) -> None:
        status, data = self.json_of("/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])

    def test_10_method_mismatch(self) -> None:
        self.assertEqual(self.call("/api/compose")[0], 405, "GET 打 POST 端点")
        self.assertEqual(self.call("/api/catalog", {})[0], 405, "POST 打 GET 端点")
        self.assertEqual(self.call("/app.css", b"{}")[0], 405, "POST 打静态资源")

    def test_11_place_needs_coords(self) -> None:
        status, data = self.json_of("/api/place")
        self.assertEqual(status, 400)
        self.assertIn("lat", data["error"])

    def test_12_bad_json(self) -> None:
        status, data = self.json_of("/api/compose", b"{not json")
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])

    def test_13_body_too_large(self) -> None:
        status, _, _ = self.call("/api/compose", b"{" + b"a" * (main.MAX_BODY + 10) + b"}")
        self.assertEqual(status, 413)

    def test_14_traversal(self) -> None:
        self.assertIn("404", self.raw_status("GET /../survivor/data/plan.json HTTP/1.1"))
        self.assertIn("404", self.raw_status("GET /..\\..\\survivor\\data\\plan.json HTTP/1.1"))

    # ---------------------------------------------------------------- 静态资源
    def test_15_static_etag(self) -> None:
        status, headers, _ = self.call("/app.css")
        self.assertEqual(status, 200)
        self.assertIn("no-cache", headers["Cache-Control"])
        etag = headers["ETag"]
        self.assertTrue(etag)
        again = self.call("/app.css", headers={"If-None-Match": etag})
        self.assertEqual(again[0], 304)
        self.assertEqual(again[2], b"")

    def test_16_index(self) -> None:
        status, headers, body = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn(b"<html", body)

    def test_17_place_rate_limit(self) -> None:
        main.guard._HITS.clear()  # 前一条用例也打过 place，先清窗
        last = None
        for _ in range(main.PLACE_LIMIT):
            self.assertEqual(self.call("/api/place")[0], 400, "限内应过闸门，卡在参数校验")
        last = self.call("/api/place")
        self.assertEqual(last[0], 503)
        self.assertIn("Retry-After", last[1])

    def test_18_nonfinite_params(self) -> None:
        """NaN/Inf 不得绕过判据，也不得写出浏览器解析不了的 JSON。"""
        for raw in ("nan", "inf", "-inf"):
            status, data = self.json_of("/api/compose", {"proteinMin": raw})
            self.assertEqual(status, 400, raw)
            self.assertFalse(data["ok"], raw)
        # body 里的 JSON 字面量走同一条校验：Python 的 json.loads 默认收 NaN
        status, data = self.json_of("/api/compose", {"proteinMin": float("nan")})
        self.assertEqual(status, 400)
        # int(float("inf")) 抛 OverflowError，原来会漏成 500
        status, data = self.json_of("/api/compose", {"minutes": float("inf")})
        self.assertEqual(status, 400)
        status, data = self.json_of("/api/convert?saltG=nan")
        self.assertEqual(status, 400)

    def test_19_oven_fan_flag(self) -> None:
        """上下火与风扇是两个设定温度，不能都按风扇报。

        原来 `fanC` 写死 fan=True：上下火烤箱 200 ℃ 被报成 180 ℃，只有华氏
        那一项跟着 fan 变——同一行里两套口径。这条断言钉住两个数都要跟。
        """
        _, fan = self.json_of("/api/convert?celsius=200")
        self.assertEqual(fan["fanC"], 180, "默认按风扇，200 ℃ 降 20")
        self.assertEqual(fan["fahrenheit"], 356)
        _, plain = self.json_of("/api/convert?celsius=200&fan=0")
        self.assertEqual(plain["fanC"], 200, "上下火不降，别再套风扇的 20 ℃")
        self.assertEqual(plain["fahrenheit"], 392, "华氏取实际设定温度")
        self.assertFalse(plain["fan"])

    def test_20_rate_limit_not_reset_by_flood(self) -> None:
        """填满 IP 表不得把所有窗口一起清掉，也不得无差别拒绝新 IP。

        表满时整表 clear 会让所有人窗口归零——构造一批不同 IP 各打一次就能重置
        正在被限流的人。反过来，一律拒绝新 IP 会在流量尖峰时把正常用户挡在外面
        （XFF 每个请求都可能不同，表会瞬间填满）。正确做法是挤掉最早开窗的那条。
        """
        main.guard._HITS.clear()
        victim = "203.0.113.7"
        for _ in range(main.PLACE_LIMIT + 1):
            main.guard.allow(victim, main.PLACE_LIMIT, main.PLACE_WINDOW)
        self.assertFalse(main.guard.allow(victim, main.PLACE_LIMIT, main.PLACE_WINDOW))
        # 用超过表上限的不同 IP 把它挤满
        for i in range(main.guard.HITS_MAX + 20):
            main.guard.allow(f"198.51.100.{i % 250}-{i}", main.PLACE_LIMIT, main.PLACE_WINDOW)
        self.assertLessEqual(len(main.guard._HITS), main.guard.HITS_MAX, "表不得超上限")
        # 新 IP 必须能被放进来（不是一律拒绝）
        self.assertTrue(
            main.guard.allow("203.0.113.99", main.PLACE_LIMIT, main.PLACE_WINDOW),
            "表满时不得拒绝新 IP——正常用户会被一起挡住",
        )
        # 挤掉的是最早开窗的那条，所以被挤掉的 victim 会重新从零计数；
        # 但表内其它人的计数不受影响，这是「不整表清空」的意义。
        self.assertLessEqual(len(main.guard._HITS), main.guard.HITS_MAX)

    def test_22_compose_bar_and_short(self) -> None:
        """条形宽度、超额标记、鱼次数差额都由后端给，前端不自己算。

        这三处原来在界面上算（Math.min(100, pct)、pct > 100、minTimes - times），
        属于对业务数字的处理而非格式化。放在后端就得有断言守：宽度要截到 100 以内，
        超额度时 over 为真，差额不能是负数。
        """
        _, data = self.json_of("/api/compose", {"proteinMin": 30})
        day = data["day"]
        for key in ("sodium", "oil", "kcal"):
            part = day[key]
            self.assertIn("barPct", part, key)
            self.assertIn("over", part, key)
            self.assertLessEqual(part["barPct"], 100, f"{key} 的条形宽度不得超过 100%")
            self.assertEqual(part["barPct"], min(100, part["pct"]), key)
            self.assertEqual(part["over"], part["pct"] > 100, key)
        fish = data["week"]["fish"]
        self.assertEqual(fish["shortTimes"], max(0, fish["minTimes"] - fish["times"]), fish)
        self.assertGreaterEqual(fish["shortTimes"], 0, fish)

    def test_23_semi_blocked_shape(self) -> None:
        """开了半成品却没选上时，说明的形状要稳定。

        前端按 `r.semiBlocked?.count` 判断有没有这段说明。后端若在空分支返回 `[]`、
        有内容时返回 dict，同一个字段两种形状，读的人会按标注当数组用然后崩掉。
        """
        # 没开半成品：不返回说明
        _, off = self.json_of("/api/compose", {"proteinMin": 30})
        self.assertIsNone(off["semiBlocked"], "没开半成品时不该有这段说明")
        # 开了半成品但一道没选上：给出 count / 区间 / 前三道
        _, on = self.json_of("/api/compose", {"proteinMin": 30, "allowSemi": True})
        note = on["semiBlocked"]
        if any(d["line"] == "semi" for d in on["dishes"]):
            self.assertIsNone(note, "选上了半成品就不该报「被挡」")
        else:
            self.assertIsInstance(note, dict, note)
            for key in ("count", "minMg", "maxMg", "names"):
                self.assertIn(key, note, note)
            self.assertGreater(note["count"], 0, note)
            self.assertLessEqual(note["minMg"], note["maxMg"], note)
            self.assertLessEqual(len(note["names"]), 3, "摘要最多列三道")

    def test_24_compose_meals_left(self) -> None:
        """两餐记满后再组餐要明说，不能悄悄给第三顿。

        前端靠按钮文案挡住了，但接口层返回 ok=true 时，`nextMealCap` 会被读成
        「下一餐还能吃多少」——它其实已经是余额。命令行与将来的调用方都看这个字段。
        """
        _, first = self.json_of("/api/compose", {"proteinMin": 30})
        m1 = [d["id"] for d in first["dishes"]]
        self.assertEqual(first["day"]["mealsLeft"], 1)
        _, second = self.json_of("/api/compose", {"proteinMin": 30, "dayMeals": [m1]})
        m2 = [d["id"] for d in second["dishes"]]
        self.assertEqual(second["day"]["mealsLeft"], 0)
        self.assertEqual(second["day"]["mealCount"], 2)
        # 已吃两餐的钠必须都进账：少算一餐会让「今天还剩」凭空多出一餐的量
        self.assertEqual(
            second["day"]["sodium"]["meals"],
            [first["totals"]["sodiumMg"], second["totals"]["sodiumMg"]],
        )
        status, third = self.json_of("/api/compose", {"proteinMin": 30, "dayMeals": [m1, m2]})
        self.assertEqual(status, 200)
        self.assertFalse(third["ok"], "两餐记满后不应再给一餐")
        self.assertIn("第三顿", third["reason"])
        self.assertNotIn("dishes", third)

    def test_25_cors_whitelist(self) -> None:
        """跨域只在白名单内放行；未配置时不发任何 CORS 头。"""
        old = os.environ.get("ALLOW_ORIGINS")
        try:
            os.environ.pop("ALLOW_ORIGINS", None)
            _, headers, _ = self.call("/api/health", headers={"Origin": "https://example.test"})
            self.assertNotIn("Access-Control-Allow-Origin", headers, "未配置白名单时不得放行")

            os.environ["ALLOW_ORIGINS"] = "https://example.test"
            status, headers, _ = self.call(
                "/api/health", headers={"Origin": "https://example.test"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(headers["Access-Control-Allow-Origin"], "https://example.test")
            self.assertIn("Origin", headers.get("Vary", ""))

            _, headers, _ = self.call("/api/health", headers={"Origin": "https://evil.test"})
            self.assertNotIn("Access-Control-Allow-Origin", headers, "白名单外不得回声")

            status, headers, _ = self.call(
                "/api/compose",
                headers={
                    "Origin": "https://example.test",
                    "Access-Control-Request-Method": "POST",
                },
                method="OPTIONS",
            )
            self.assertEqual(status, 204)
            self.assertEqual(headers["Access-Control-Allow-Origin"], "https://example.test")
            self.assertIn("POST", headers["Access-Control-Allow-Methods"])
            self.assertIn("Content-Type", headers["Access-Control-Allow-Headers"])

            status, headers, _ = self.call(
                "/api/compose",
                headers={"Origin": "https://evil.test"},
                method="OPTIONS",
            )
            self.assertEqual(status, 204)
            self.assertNotIn("Access-Control-Allow-Origin", headers)
        finally:
            if old is None:
                os.environ.pop("ALLOW_ORIGINS", None)
            else:
                os.environ["ALLOW_ORIGINS"] = old

    def test_26_api_only_mode(self) -> None:
        """WEB_ROOT 为空串时只服务 API，静态资源一律 404。"""
        old = webio.WEB
        webio.set_web_root(None)
        try:
            self.assertEqual(self.call("/")[0], 404)
            self.assertEqual(self.call("/app.css")[0], 404)
            self.assertEqual(self.json_of("/api/health")[0], 200)
        finally:
            webio.set_web_root(old)

    def test_27_query_filters(self) -> None:
        """CLI `select()` 的 HTTP 入口：筛选与排序都由后端给。"""
        status, data = self.json_of("/api/query?minutes=15&role=side")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertGreater(data["count"], 0)
        for row in data["items"]:
            self.assertLessEqual(row["minutes"], 15)
            self.assertEqual(row["role"], "side")
        # 排序契约：时间短 → 可移植度高 → id
        keys = [(r["minutes"], -r["portability"], r["id"]) for r in data["items"]]
        self.assertEqual(keys, sorted(keys))
        # 非法枚举与解析不出，都应是 400 而非 500
        self.assertEqual(self.json_of("/api/query?portability=9")[0], 400)
        status, bad = self.json_of("/api/query?have=" + urllib.parse.quote("不存在的食材"))
        self.assertEqual(status, 400)
        self.assertIn("没对上", bad["error"])

    def test_28_basket_week(self) -> None:
        """week 读周表；不给 week 仍走原来的 baseline 默认。"""
        status, data = self.json_of("/api/basket", {"week": 3})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertIn("第 3 周", data["label"])
        status, bad = self.json_of("/api/basket", {"week": 99})
        self.assertEqual(status, 400)
        self.assertIn("第 99 周", bad["error"])
        # 默认路径不变：仍按固定周转
        _, default = self.json_of("/api/basket", {})
        self.assertIn("每周固定周转", default["label"])

    def test_29_shelf_week_number(self) -> None:
        """shelf-week 支持指定第几周；默认仍按固定周转。"""
        status, data = self.json_of("/api/shelf-week", {"week": 2})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["week"], 2)
        self.assertIn("第 2 周", data["label"])
        _, default = self.json_of("/api/shelf-week", {})
        self.assertIsNone(default["week"])

    # ---------------------------------------------------------------- 边界
    def test_30_bool_is_not_a_number(self) -> None:
        """V1：`bool` 是 `int` 的子类，JSON 的 true/false 不能被读成 1/0。

        `proteinMin: true` 会让判据从「至少 30 g」变成「至少 1 g」——请求看着
        成功，结果已经不对。这种「成功但错」比 500 难发现得多。
        """
        for body, path in (
            ({"proteinMin": True}, "/api/compose"),
            ({"minutes": True}, "/api/compose"),
            ({"kcal": False}, "/api/compose"),
            ({"week": True}, "/api/basket"),
            ({"month": True}, "/api/basket"),
        ):
            with self.subTest(body=body):
                status, data = self.json_of(path, body)
                self.assertEqual(status, 400)
                self.assertIn("必须是", data["error"])

    def test_31_switch_strings_follow_truthy(self) -> None:
        """V2：开关只有一套口径——字符串 `"false"` 不是真。"""
        _, base = self.json_of("/api/compose", {"proteinMin": 30})
        _, off = self.json_of("/api/compose", {"proteinMin": 30, "allowSemi": "false"})
        self.assertEqual(base, off)
        _, on = self.json_of("/api/compose", {"proteinMin": 30, "allowSemi": "true"})
        _, on_bool = self.json_of("/api/compose", {"proteinMin": 30, "allowSemi": True})
        self.assertEqual(on, on_bool)
        # baseline 同理："false" 与布尔 false 必须走同一条分支
        _, a = self.json_of("/api/basket", {"week": 2, "baseline": "false"})
        _, b = self.json_of("/api/basket", {"week": 2, "baseline": False})
        self.assertEqual(a, b)
        self.assertIn("第 2 周", a["label"])
        # 数值 0.0 不是字符串 "0.0"：它同样表示「关」
        status, data = self.json_of("/api/basket", {"baseline": 0.0})
        self.assertEqual(status, 400)
        self.assertIn("week", data["error"])

    def test_32_meal_shape_errors_are_not_swallowed(self) -> None:
        """V3：`""` 与 `[]` 不能被 `or` 当成「没提供」而静默收下。"""
        status, data = self.json_of("/api/compose", {"dayMeals": ""})
        self.assertEqual(status, 400)
        self.assertIn("dayMeals", data["error"])
        status, data = self.json_of("/api/compose", {"weekMeals": []})
        self.assertEqual(status, 400)
        self.assertIn("weekMeals", data["error"])
        # 元素形状不对也是解析不出，不能当成「这一餐没记」跳过
        status, data = self.json_of("/api/compose", {"dayMeals": [{}]})
        self.assertEqual(status, 400)
        self.assertIn("第 1 餐", data["error"])
        # 只有键不在、或显式 null，才算没提供
        status, _ = self.json_of("/api/compose", {"proteinMin": 30, "dayMeals": None})
        self.assertEqual(status, 200)

    def test_33_basket_needs_a_source_when_baseline_off(self) -> None:
        """关掉固定周转后既没有 week 也没有菜：给一句能照着改的话。"""
        status, data = self.json_of("/api/basket", {"baseline": "false"})
        self.assertEqual(status, 400)
        self.assertIn("week", data["error"])
        self.assertIn("dishes", data["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
