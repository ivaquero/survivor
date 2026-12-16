"""定位与天气：把「你现在在哪、天气要不要算进菜价」变成一次服务端请求。

前端只负责给坐标（浏览器定位或 IP 定位），本文件做三件事：

1. 坐标 → 城市：BigDataCloud 反向地理编码，`localityLanguage=zh-Hans`，无需 key。
2. 坐标 → 未来三天预报：Open-Meteo，无需 key。
3. 预报 → `market.json` 的三种天气事件（heat / rainstorm / coldwave）。

判据不是这里发明的，是 `data/market.json` 的 `weather[].trigger`：

    heat       ≥ 35 ℃ 连续 3 天
    coldwave   ≤ 0 ℃ 或降雪
    rainstorm  暴雨预警或台风过境（按 24 h ≥ 50 mm、阵风 ≥ 10 级、雷暴/大暴雨代码折算）

所以本文件只把数值翻译成这三个 id，系数与半衰期仍只在 market.json。改判据先改
`trigger` 那段文字，再改这里的三个常数——两边不一致时以 JSON 为准。

两处失败都不阻断页面：网络不通就抛 `PlaceError`，前端退回「手动选地点与天气」，
仍然能算出采购单，只是少了自动折算。
"""

from __future__ import annotations

import datetime
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://api.bigdatacloud.net/data/reverse-geocode-client"
UA = "survivor/1.0 (+https://github.com/ivaquero/survivor)"
TIMEOUT = 5.0

# 判据常数，与 market.json 的 weather[].trigger 一一对应
HEAT_C = 35.0  # 高温：≥ 35 ℃ 连续 3 天
HEAT_DAYS = 3
COLD_C = 0.0  # 寒潮：≤ 0 ℃ 或降雪
RAIN_MM = 50.0  # 暴雨：24 h 降水量 ≥ 50 mm
GUST_MS = 24.5  # 10 级风；台风外围常见门槛，取整到蒲福风级

# WMO 天气代码分组（Open-Meteo 用这套）
SNOW_CODES = {71, 73, 75, 77, 85, 86}
STORM_CODES = {65, 67, 82, 95, 96, 99}
CODE_LABEL = {
    0: "晴",
    1: "晴间少云",
    2: "多云",
    3: "阴",
    45: "雾",
    48: "冻雾",
    51: "小毛毛雨",
    53: "毛毛雨",
    55: "大毛毛雨",
    56: "冻毛毛雨",
    57: "强冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "米雪",
    80: "阵雨",
    81: "强阵雨",
    82: "暴雨",
    85: "阵雪",
    86: "强阵雪",
    95: "雷阵雨",
    96: "雷暴伴冰雹",
    99: "强雷暴伴冰雹",
}

# 城市 → 价格档。档位名称与系数仍只在 market.json 的 locations 里；
# 这里只是把识别到的城市归到哪个 id，未收录的按二线估，并如实说明。
TIER1 = ("北京", "上海", "广州", "深圳")
ORIGIN = (
    "潍坊",
    "寿光",
    "烟台",
    "湛江",
    "茂名",
    "赣州",
    "周口",
    "商丘",
    "菏泽",
    "临沂",
)

_CACHE: dict[tuple[float, float], tuple[float, dict]] = {}
CACHE_TTL = 30 * 60  # 秒；天气半小时一变足够，也省着点用免费额度
CACHE_MAX = 64


class PlaceError(Exception):
    """外部服务不可用或返回不合法。由 api 层翻成 4xx/5xx。"""


def _get(url: str, params: dict[str, Any]) -> dict:
    """一次 JSON GET，带上超时与 UA。任何异常都收成 PlaceError。"""
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise PlaceError(f"外部服务返回 {e.code}（{urllib.parse.urlparse(url).netloc}）")
    except urllib.error.URLError as e:
        raise PlaceError(f"连不上 {urllib.parse.urlparse(url).netloc}：{e.reason}")
    except (TimeoutError, json.JSONDecodeError) as e:
        raise PlaceError(f"外部服务响应异常：{e.__class__.__name__}")


# ---------------------------------------------------------------- 城市
def _clean_city(name: str) -> str:
    return (name or "").strip().removesuffix("市").removesuffix("地区")


def city_of(lat: float, lon: float) -> dict:
    """坐标 → 城市。反向地理编码失败不算致命，返回空城市名继续算天气。"""
    try:
        g = _get(GEOCODE_URL, {"latitude": lat, "longitude": lon, "localityLanguage": "zh-Hans"})
    except PlaceError:
        return {"city": "", "region": "", "country": "", "citySource": "none"}
    city = _clean_city(g.get("city") or g.get("locality") or "")
    return {
        "city": city,
        "region": g.get("principalSubdivision") or "",
        "country": g.get("countryName") or "",
        "citySource": "geocode",
    }


def tier_of(city: str) -> dict:
    """城市 → 价格档 id。未收录按二线估，并在 note 里说清楚是估的。"""
    if city in TIER1:
        return {"id": "tier1", "guess": False, "why": "一线城市"}
    if city in ORIGIN:
        return {"id": "origin", "guess": False, "why": "产地城市"}
    if city:
        return {"id": "tier2", "guess": True, "why": f"{city} 未收录，按二线估"}
    return {"id": "tier1", "guess": True, "why": "没识别到城市，按基准价"}


# ---------------------------------------------------------------- 天气
def forecast(lat: float, lon: float) -> dict:
    """未来三天预报，只取判据用得上的几个量。"""
    f = _get(
        FORECAST_URL,
        {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,weather_code,wind_gusts_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
            "timezone": "auto",
            # 阵风默认是 km/h，不显式要 m/s 会把 8 级风读成台风
            "wind_speed_unit": "ms",
            "forecast_days": 3,
        },
    )
    cur = f.get("current") or {}
    day = f.get("daily") or {}
    times = day.get("time")
    if not isinstance(times, list):
        raise PlaceError("预报里没有逐日数据")

    def series(key):
        """daily 下的某个变量数组；缺项或形状不对时按空数组处理。"""
        seq = day.get(key)
        return seq if isinstance(seq, list) else []

    def at(seq, i):
        """按下标取值，短一格补 None。

        Open-Meteo 的 daily 各数组理论上等长，但外部接口的「理论上」不能当契约：
        以前这里直接写 day[key][i]，一旦某个变量少一格就是 IndexError → 500。
        """
        return seq[i] if i < len(seq) else None

    codes = series("weather_code")
    tmaxs = series("temperature_2m_max")
    tmins = series("temperature_2m_min")
    precips = series("precipitation_sum")
    # 日期是唯一的必需项：`resolve()` 要用它取月份与「今天」。数值缺项按 None
    # 处理，`classify()` 本来就让缺项的那天不进温度判据。
    # `resolve()` 会用 date[5:7] 取月份：只查长度会把 "abcdefghij" 也放进来，
    # int("fg") → ValueError → 500。这里就按 ISO 日期卡住，坏日期当作没有该天。
    iso = re.compile(r"\d{4}-\d{2}-\d{2}")
    days = [
        {
            "date": date,
            "code": at(codes, i),
            "tmax": at(tmaxs, i),
            "tmin": at(tmins, i),
            "precip": at(precips, i),
        }
        for i, date in enumerate(times)
        if isinstance(date, str) and iso.fullmatch(date)
    ]
    if not days:
        raise PlaceError("预报里没有逐日数据")
    return {
        "current": {
            "tempC": cur.get("temperature_2m"),
            "code": cur.get("weather_code"),
            "gustMs": cur.get("wind_gusts_10m"),
        },
        "days": days,
        "timezone": f.get("timezone") or "",
    }


def _deg(v: float | None) -> str:
    """温度措辞：缺值（个别格点返回 null）不参与判据，也不能在 f-string 里炸掉。"""
    return f"{v:.0f} ℃" if v is not None else "—"


def classify(fc: dict) -> dict:
    """预报 → 三种天气事件之一，附一句为什么。

    优先级 rainstorm > coldwave > heat：台风天也常常很热，但叶菜涨幅由暴雨主导
    （市场系数 1.4–2.0 对 1.3–1.8），把它算成高温会低估。
    """
    days = fc["days"]
    cur = fc["current"]
    codes = [d["code"] for d in days] + ([cur["code"]] if cur["code"] is not None else [])
    heaviest = max(days, key=lambda d: d["precip"] or 0)
    gust = cur["gustMs"] or 0
    # 逐日极值可能缺项；缺项的那天不进温度判据，其余照样判
    temps = [d for d in days if d["tmin"] is not None and d["tmax"] is not None]
    tmin = min((d["tmin"] for d in temps), default=None)
    hot = [d for d in days[:HEAT_DAYS] if (d["tmax"] or -99) >= HEAT_C]

    if (heaviest["precip"] or 0) >= RAIN_MM:
        return {
            "kind": "rainstorm",
            "reason": f"{heaviest['date']} 降水 {heaviest['precip']:.0f} mm，按暴雨计",
        }
    if gust >= GUST_MS:
        return {"kind": "rainstorm", "reason": f"当前阵风 {gust:.0f} m/s，按台风外围计"}
    if STORM_CODES & {c for c in codes if c is not None}:
        return {"kind": "rainstorm", "reason": "预报有雷暴或大暴雨，按暴雨计"}
    if tmin is not None and tmin <= COLD_C:
        cold_day = min(temps, key=lambda d: d["tmin"])
        return {"kind": "coldwave", "reason": f"{cold_day['date']} 最低 {tmin:.0f} ℃，按寒潮计"}
    if SNOW_CODES & {c for c in codes if c is not None}:
        return {"kind": "coldwave", "reason": "预报有降雪，按寒潮计"}
    if len(hot) >= HEAT_DAYS:
        peak = max(d["tmax"] for d in hot)
        return {
            "kind": "heat",
            "reason": f"连续 {HEAT_DAYS} 天 ≥ {HEAT_C:.0f} ℃（最高 {peak:.0f} ℃）",
        }
    tmax = max((d["tmax"] for d in temps), default=None)
    return {
        "kind": "none",
        "reason": (
            f"三天最高 {_deg(tmax)}、最低 {_deg(tmin)}、"
            f"降水最多 {heaviest['precip'] or 0:.0f} mm，都没到门槛"
        ),
    }


# ---------------------------------------------------------------- 组装
def resolve(lat: float, lon: float, refresh: bool = False) -> dict:
    """坐标 → 前端要的全部字段。同一格点 30 分钟内复用，避免重复请求。"""
    key = (round(lat, 2), round(lon, 2))
    if refresh:
        _CACHE.pop(key, None)
    hit = _CACHE.get(key)
    now = datetime.datetime.now(tz=datetime.UTC).timestamp()
    if hit and now - hit[0] < CACHE_TTL:
        return {**hit[1], "cached": True}

    fc = forecast(lat, lon)
    where = city_of(lat, lon)
    tier = tier_of(where["city"])
    weather = classify(fc)
    cur = fc["current"]
    first = fc["days"][0]

    out = {
        "ok": True,
        "lat": round(lat, 3),
        "lon": round(lon, 3),
        **where,
        "location": tier["id"],
        "locationGuess": tier["guess"],
        "locationWhy": tier["why"],
        # 月份取当地日期，不取服务器时钟：跨时区或跨零点时报价季节才对得上
        "month": int(first["date"][5:7]),
        "today": first["date"],
        "tempC": cur["tempC"] if cur["tempC"] is not None else first["tmax"],
        "codeLabel": CODE_LABEL.get(
            cur["code"] if cur["code"] is not None else first["code"], "天气"
        ),
        "kind": weather["kind"],
        "reason": weather["reason"],
        "days": [
            {
                "date": d["date"][5:],
                "codeLabel": CODE_LABEL.get(d["code"], ""),
                "tmax": d["tmax"],
                "tmin": d["tmin"],
                "precip": d["precip"],
            }
            for d in fc["days"]
        ],
        "timezone": fc["timezone"],
        "fetchedAt": datetime.datetime.now(tz=datetime.UTC).isoformat(timespec="seconds"),
        "cached": False,
    }
    if len(_CACHE) >= CACHE_MAX:
        _CACHE.clear()  # 单机内存缓存，满了整清，不做 LRU
    _CACHE[key] = (now, out)
    return out
