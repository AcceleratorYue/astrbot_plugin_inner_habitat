"""Free OSM-stack geographic adapters, geocode cache/throttle and built-in offline landmarks (P3).

Zero-LLM, key-free external services:
- Nominatim (`https://nominatim.openstreetmap.org/search`): 30-day `world_geocache` cache +
  class-level serialized `time.monotonic()` throttle (>= `rate_limit_sec`, default 1.1s).
- Overpass (`https://overpass-api.de/api/interpreter`): nearby real POIs (`nearby_pois`), always degrades to `[]`.
- Open-Meteo (`https://api.open-meteo.com/v1/forecast`): destination local weather (never touches home weather cache).
- Wikipedia (`https://zh.wikipedia.org/api/rest_v1/page/summary/<title>`): short `extract` summary cached in `world_geocache`.

All HTTP calls are injectable via `http_get` / `http_post` so tests can run 100% offline with call counters.
Default HTTP client is `httpx.Client(trust_env=False, timeout=...)` with a compliant `User-Agent`.
"""
from __future__ import annotations

import inspect
import json
import math
import threading
import time
import urllib.parse
from typing import Any, Callable

UA_STR = "InnerHabitat-StarryBay-World/1.0 (https://github.com/AcceleratorYue/astrbot_plugin_inner_habitat)"
USER_AGENT = UA_STR
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WIKIPEDIA_SUMMARY_URL = "https://zh.wikipedia.org/api/rest_v1/page/summary/"
GEOCACHE_TTL_SEC = 30 * 24 * 3600.0


# 18 built-in real-coordinate landmarks with verified public geographic facts (no fabricated trivia).
OFFLINE_LANDMARKS: list[dict[str, Any]] = [
    {
        "slug": "tj_wudadao",
        "place_name": "天津·五大道文化旅游区",
        "aliases": ["五大道", "天津五大道", "五大道文化旅游区", "天津五大道文化旅游区", "五大道景区"],
        "lat": 39.1130,
        "lon": 117.1990,
        "address_label": "中国天津市和平区五大道文化旅游区",
        "country_code": "cn",
        "tags": ["tj", "north", "historic"],
        "wiki_title": "五大道",
        "cultural_summary": "五大道位于天津和平区，是保留有众多近代洋楼建筑的历史文化街区，以马场道、睦南道、大理道、常德道、重庆道等道路围合而成，素有万国建筑博览会之称。",
    },
    {
        "slug": "tj_haihe",
        "place_name": "天津·海河风景区（天津之眼）",
        "aliases": ["天津之眼", "海河", "海河风景区", "天津海河", "天津之眼摩天轮", "海河天津之眼"],
        "lat": 39.1536,
        "lon": 117.1800,
        "address_label": "中国天津市红桥区三岔河口永乐桥海河风景区",
        "country_code": "cn",
        "tags": ["tj", "river", "night_view"],
        "wiki_title": "天津之眼",
        "cultural_summary": "海河是贯穿天津城区的河流，永乐桥上的天津之眼是一座跨河建设、桥轮合一的摩天轮，是天津颇具辨识度的城市地标与夜景景观。",
    },
    {
        "slug": "bj_gugong",
        "place_name": "北京·故宫/景山",
        "aliases": ["北京故宫", "故宫", "故宫博物院", "景山", "紫禁城", "北京故宫景山"],
        "lat": 39.9163,
        "lon": 116.3972,
        "address_label": "中国北京市东城区景山前街4号故宫博物院",
        "country_code": "cn",
        "tags": ["bj", "historic"],
        "wiki_title": "北京故宫",
        "cultural_summary": "北京故宫是明清两代的皇家宫殿，旧称紫禁城，位于北京中轴线中心，是世界上现存规模最大、保存最为完整的木质结构古建筑群之一。",
    },
    {
        "slug": "sh_waitan",
        "place_name": "上海·外滩",
        "aliases": ["外滩", "上海外滩", "外滩万国建筑博览群"],
        "lat": 31.2400,
        "lon": 121.4900,
        "address_label": "中国上海市黄浦区中山东一路外滩",
        "country_code": "cn",
        "tags": ["sh", "river", "modern"],
        "wiki_title": "外滩",
        "cultural_summary": "外滩位于上海黄浦区黄浦江畔，沿街矗立着多幢近代西式风格历史建筑，与隔江相望的陆家嘴摩天大楼群共同构成上海标志性城市天际线。",
    },
    {
        "slug": "hz_xihu",
        "place_name": "杭州·西湖",
        "aliases": ["西湖", "杭州西湖", "西湖风景名胜区", "杭州西湖风景名胜区"],
        "lat": 30.2425,
        "lon": 120.1488,
        "address_label": "中国浙江省杭州市西湖区西湖风景名胜区",
        "country_code": "cn",
        "tags": ["hz", "lake", "tea"],
        "wiki_title": "西湖",
        "cultural_summary": "西湖位于浙江省杭州市西部，三面环山、一面临城，湖中有三岛，周边分布着苏堤、白堤、断桥、雷峰塔与龙井茶园等著名自然与人文景观。",
    },
    {
        "slug": "cd_kuanzhai",
        "place_name": "成都·宽窄巷子",
        "aliases": ["宽窄巷子", "成都宽窄巷子", "宽巷子窄巷子"],
        "lat": 30.6630,
        "lon": 104.0550,
        "address_label": "中国四川省成都市青羊区长顺上街宽窄巷子",
        "country_code": "cn",
        "tags": ["cd", "sichuan", "spicy"],
        "wiki_title": "宽窄巷子",
        "cultural_summary": "宽窄巷子位于四川省成都市青羊区，由宽巷子、窄巷子与井巷子三条平行老街及其间四合院群落组成，是体验成都慢生活与川西风土的老街区。",
    },
    {
        "slug": "cs_taiping",
        "place_name": "长沙·太平老街/湘江",
        "aliases": ["太平老街", "长沙太平老街", "太平街", "长沙湘江", "湘江风光带"],
        "lat": 28.1920,
        "lon": 112.9760,
        "address_label": "中国湖南省长沙市天心区太平老街湘江畔",
        "country_code": "cn",
        "tags": ["cs", "hunan", "spicy"],
        "wiki_title": "太平街",
        "cultural_summary": "太平老街位于湖南省长沙市天心区湘江东岸，是长沙保留较完整的古街巷之一，街内汇集传统商铺、地方小吃与湘江沿岸城市景观。",
    },
    {
        "slug": "xa_dayanta",
        "place_name": "西安·大雁塔/大唐不夜城",
        "aliases": ["大雁塔", "西安大雁塔", "大唐不夜城", "大慈恩寺大雁塔"],
        "lat": 34.2186,
        "lon": 108.9640,
        "address_label": "中国陕西省西安市雁塔区大慈恩寺大雁塔南广场",
        "country_code": "cn",
        "tags": ["xa", "northwest", "noodle"],
        "wiki_title": "大雁塔",
        "cultural_summary": "大雁塔坐落于陕西省西安市大慈恩寺内，始建于唐代永徽年间，是玄奘法师主持修建以保存经卷的砖塔，周边有大雁塔广场与大唐不夜城步行街。",
    },
    {
        "slug": "nj_fuzimiao",
        "place_name": "南京·夫子庙秦淮风光带",
        "aliases": ["夫子庙", "南京夫子庙", "秦淮河", "秦淮风光带", "南京夫子庙秦淮河"],
        "lat": 32.0205,
        "lon": 118.7880,
        "address_label": "中国江苏省南京市秦淮区贡院街夫子庙秦淮风光带",
        "country_code": "cn",
        "tags": ["nj", "river", "snack"],
        "wiki_title": "夫子庙",
        "cultural_summary": "南京夫子庙坐落于秦淮河畔，始建于东晋咸康年间，是供奉祭祀孔子的文庙建筑群，周边秦淮风光带以画舫水巷与金陵小吃闻名。",
    },
    {
        "slug": "wh_jiangtan",
        "place_name": "武汉·江汉路/江滩",
        "aliases": ["江汉路", "武汉江汉路", "汉口江滩", "江汉路步行街", "江汉关"],
        "lat": 30.5850,
        "lon": 114.2950,
        "address_label": "中国湖北省武汉市江汉区江汉路步行街长江汉口江滩",
        "country_code": "cn",
        "tags": ["wh", "hubu", "noodle"],
        "wiki_title": "江汉路",
        "cultural_summary": "江汉路步行街位于湖北省武汉市汉口，直通长江边的汉口江滩，沿线保留多栋近代租界时期建筑，是武汉热闹的商业街与滨水休闲地带。",
    },
    {
        "slug": "xm_gulangyu",
        "place_name": "厦门·鼓浪屿",
        "aliases": ["鼓浪屿", "厦门鼓浪屿", "鼓浪屿岛"],
        "lat": 24.4467,
        "lon": 118.0670,
        "address_label": "中国福建省厦门市思明区鼓浪屿",
        "country_code": "cn",
        "tags": ["xm", "sea", "fujian"],
        "wiki_title": "鼓浪屿",
        "cultural_summary": "鼓浪屿是福建省厦门市思明区所辖的一座小岛，与厦门岛隔海相望，岛上遍布中外风格的历史建筑、钢琴文化与海滨步道，被列为世界文化遗产。",
    },
    {
        "slug": "sy_yalong",
        "place_name": "三亚·亚龙湾海滩",
        "aliases": ["亚龙湾", "三亚亚龙湾", "亚龙湾海滩", "三亚亚龙湾海滩"],
        "lat": 18.2140,
        "lon": 109.6410,
        "address_label": "中国海南省三亚市吉阳区亚龙湾国家旅游度假区海滩",
        "country_code": "cn",
        "tags": ["sy", "beach", "tropical"],
        "wiki_title": "亚龙湾",
        "cultural_summary": "亚龙湾位于海南省三亚市东南沿海，是一片月牙形海湾，拥有细腻的沙滩与清澈海水，是中国著名的热带海滨度假胜地。",
    },
    {
        "slug": "qd_zhanqiao",
        "place_name": "青岛·栈桥/八大关",
        "aliases": ["栈桥", "青岛栈桥", "八大关", "青岛八大关"],
        "lat": 36.0586,
        "lon": 120.3200,
        "address_label": "中国山东省青岛市市南区太平路栈桥八大关风景区",
        "country_code": "cn",
        "tags": ["qd", "sea", "beer"],
        "wiki_title": "栈桥",
        "cultural_summary": "青岛栈桥位于山东省青岛市市南区青岛湾北侧，桥南端建有回澜阁，附近海滨丘陵间分布着以八大关道路命名的近代别墅建筑群。",
    },
    {
        "slug": "hrb_zhongyang",
        "place_name": "哈尔滨·中央大街/松花江畔",
        "aliases": ["中央大街", "哈尔滨中央大街", "松花江畔", "哈尔滨松花江畔", "圣索菲亚教堂", "索菲亚教堂"],
        "lat": 45.7710,
        "lon": 126.6180,
        "address_label": "中国黑龙江省哈尔滨市道里区中央大街松花江畔",
        "country_code": "cn",
        "tags": ["hrb", "snow", "northeast"],
        "wiki_title": "中央大街",
        "cultural_summary": "中央大街位于黑龙江省哈尔滨市道里区，是一条铺有面包石的百年步行街，两侧汇聚多栋欧式与折衷主义历史建筑，北端通往松花江畔与防洪纪念塔广场。",
    },
    {
        "slug": "tokyo_asakusa",
        "place_name": "东京·浅草寺",
        "aliases": ["浅草寺", "东京浅草寺", "浅草", "雷门", "东京浅草"],
        "lat": 35.7148,
        "lon": 139.7967,
        "address_label": "日本东京都台东区浅草浅草寺",
        "country_code": "jp",
        "tags": ["tokyo", "temple", "historic", "jp"],
        "wiki_title": "浅草寺",
        "cultural_summary": "浅草寺位于日本东京都台东区浅草，是东京都内历史最悠久的寺院，入口处的雷门大灯笼与通往本堂的仲见世商店街是当地标志性景观。",
    },
    {
        "slug": "dali_erhai",
        "place_name": "大理·洱海",
        "aliases": ["洱海", "大理洱海", "苍山洱海", "洱海边"],
        "lat": 25.8000,
        "lon": 100.1900,
        "address_label": "中国云南省大理白族自治州大理市洱海湖畔",
        "country_code": "cn",
        "tags": ["dali", "lake", "yunnan", "erhai"],
        "wiki_title": "洱海",
        "cultural_summary": "洱海位于云南省大理白族自治州大理市，是高原淡水湖泊，因湖形狭长似耳得名，西靠苍山、东接环海公路，以苍山洱海的高原湖光山色著称。",
    },
    {
        "slug": "cq_hongyadong",
        "place_name": "重庆·洪崖洞",
        "aliases": ["洪崖洞", "重庆洪崖洞", "洪崖洞民俗风貌区", "洪崖洞夜景"],
        "lat": 29.5625,
        "lon": 106.5780,
        "address_label": "中国重庆市渝中区嘉陵江滨江路洪崖洞",
        "country_code": "cn",
        "tags": ["cq", "spicy", "night_view"],
        "wiki_title": "洪崖洞",
        "cultural_summary": "洪崖洞位于重庆市渝中区嘉陵江畔，以依山就势而建的吊脚楼建筑群和夜间灯光景观闻名，周边紧邻重庆解放碑与嘉陵江滨江步道。",
    },
    {
        "slug": "hk_victoria",
        "place_name": "香港·维多利亚港",
        "aliases": ["维多利亚港", "维港", "香港维多利亚港", "尖沙咀海滨", "香港维港"],
        "lat": 22.2940,
        "lon": 114.1690,
        "address_label": "中国香港特别行政区九龙尖沙咀维多利亚港海滨",
        "country_code": "hk",
        "tags": ["hk", "harbor", "night_view", "sea"],
        "wiki_title": "维多利亚港",
        "cultural_summary": "维多利亚港位于香港岛与九龙半岛之间，是香港最负盛名的天然海港，两岸汇聚摩天大楼天际线、天星小轮与海滨长廊景观。",
    },
]


def norm_query(query: str) -> str:
    return str(query or "").strip().lower()


def estimate_utc_offset_sec(lon: float) -> int:
    try:
        offset_h = int(round(float(lon) / 15.0))
    except Exception:
        offset_h = 8
    offset_h = max(-12, min(14, offset_h))
    return offset_h * 3600 if offset_h != 0 else 28800 if lon == 0 else 0


def _compact_name(s: str) -> str:
    for ch in ("·", " ", "　", "-", "_", "/", "（", "）", "(", ")"):
        s = s.replace(ch, "")
    return s.strip().lower()


def match_offline_landmarks(query: str, limit: int | None = None) -> list[dict[str, Any]]:
    """Fuzzy-match offline landmarks by `place_name` and `aliases` (exact > substring > reverse-substring)."""
    ql = norm_query(query)
    if not ql:
        return []
    qc = _compact_name(ql)
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, lm in enumerate(OFFLINE_LANDMARKS):
        names = [str(lm.get("place_name") or ""), *[str(a) for a in (lm.get("aliases") or [])]]
        best = 0
        for nm_raw in names:
            nl = norm_query(nm_raw)
            if not nl:
                continue
            nc = _compact_name(nl)
            score = 0
            if ql == nl or (qc and qc == nc):
                score = 1000 + len(nl)
            elif len(ql) >= 2 and (ql in nl or (len(qc) >= 2 and qc in nc)):
                score = 500 + min(len(nl), len(ql)) * 2 + (30 if nc == qc else 0)
            elif len(nl) >= 2 and nl in ql:
                score = 300 + len(nl)
            if score > best:
                best = score
        if best > 0:
            scored.append((best, -idx, lm))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    out = [lm for _, _, lm in scored]
    return out[: int(limit)] if limit is not None else out


def find_offline_landmark(query: str) -> dict[str, Any] | None:
    matches = match_offline_landmarks(query, limit=1)
    return matches[0] if matches else None


def landmark_to_candidate(lm: dict[str, Any]) -> dict[str, Any]:
    return {
        "place_name": str(lm.get("place_name") or ""),
        "address_label": str(lm.get("address_label") or ""),
        "lat": float(lm.get("lat") or 0.0),
        "lon": float(lm.get("lon") or 0.0),
        "source": "builtin_offline",
    }


def normalize_weather_dict(w: Any, now: float | None = None) -> dict[str, Any]:
    """Normalize `WeatherSnapshot`, object or dict into the P3 weather dict schema (`temp_c`, `weather_label`, `kind`)."""
    from .weather_engine import infer_weather_kind

    now_ts = float(now if now is not None else time.time())
    if w is None:
        return {}
    if isinstance(w, dict):
        raw_temp = w.get("temp_c", None)
        if raw_temp is None:
            return {}
        try:
            temp_c = float(raw_temp)
        except Exception:
            return {}
        label = str(w.get("weather_label") or w.get("label") or "多云")
        kind = str(w.get("kind") or w.get("weather_kind") or "").strip()
        if not kind:
            kind = infer_weather_kind(label, bool(w.get("is_rain_or_snow")), wmo_code=w.get("weather_code"))
        out: dict[str, Any] = {
            "temp_c": round(temp_c, 1),
            "weather_label": label,
            "kind": kind,
            "_fetched_at": float(w.get("_fetched_at") or w.get("updated_at") or now_ts),
        }
        for k in ("sunrise_hour", "sunset_hour"):
            if w.get(k) is not None:
                try:
                    out[k] = round(float(w[k]), 2)
                except Exception:
                    pass
        if w.get("apparent_temp_c") is not None:
            try:
                out["apparent_temp_c"] = round(float(w["apparent_temp_c"]), 1)
            except Exception:
                pass
        if w.get("timezone"):
            out["timezone"] = str(w["timezone"])
        if w.get("utc_offset_sec") is not None:
            try:
                out["utc_offset_sec"] = int(w["utc_offset_sec"])
            except Exception:
                pass
        return out

    # Dataclass / object (`WeatherSnapshot`) compatibility via getattr
    raw_temp = getattr(w, "temp_c", None)
    if raw_temp is None:
        return {}
    try:
        temp_c = float(raw_temp)
    except Exception:
        return {}
    label = str(getattr(w, "weather_label", "") or "多云")
    kind = str(getattr(w, "kind", "") or getattr(w, "weather_kind", "") or "").strip() or infer_weather_kind(label)
    out = {
        "temp_c": round(temp_c, 1),
        "weather_label": label,
        "kind": kind,
        "_fetched_at": float(getattr(w, "_fetched_at", 0.0) or getattr(w, "updated_at", 0.0) or now_ts),
    }
    for k in ("sunrise_hour", "sunset_hour"):
        val = getattr(w, k, None)
        if val is not None:
            try:
                out[k] = round(float(val), 2)
            except Exception:
                pass
    app_t = getattr(w, "apparent_temp_c", None)
    if app_t is not None:
        try:
            out["apparent_temp_c"] = round(float(app_t), 1)
        except Exception:
            pass
    return out


def _call_http(fn: Callable[..., Any], url: str, kwargs: dict[str, Any]) -> Any:
    """Invoke injected or default HTTP callable once, filtering unsupported kwargs for narrow fakes."""
    call_kwargs = dict(kwargs)
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if not has_var_kw:
            call_kwargs = {k: v for k, v in call_kwargs.items() if k in params}
    except Exception:
        pass
    return fn(url, **call_kwargs)


def _unwrap_response(res: Any) -> tuple[Any, int | None]:
    """Support parsed JSON returns as well as httpx-like Response objects from injected fakes."""
    status: int | None = None
    if res is not None and hasattr(res, "status_code"):
        try:
            status = int(res.status_code)
        except Exception:
            status = None
    if isinstance(res, dict) and "status_code" in res and isinstance(res.get("status_code"), int):
        status = int(res["status_code"])
    if res is not None and not isinstance(res, (dict, list, str, int, float)) and callable(getattr(res, "json", None)):
        if status is not None and status >= 400:
            return None, status
        try:
            return res.json(), status
        except Exception:
            return None, status
    return res, status


def _parse_hhmm_h(value: Any) -> float | None:
    try:
        s = str(value or "")
        if "T" in s:
            s = s.split("T", 1)[1]
        parts = s.split(":")
        if len(parts) >= 2:
            return round(int(parts[0]) + int(parts[1]) / 60.0, 2)
    except Exception:
        pass
    return None


class MapProvider:
    """Base interface marker for geographic map providers."""

    def geocode(self, query: str, limit: int = 5) -> list[dict[str, Any]]:  # pragma: no cover - interface
        raise NotImplementedError

    def nearby_pois(self, lat: float, lon: float, radius_m: int = 1500, limit: int = 20) -> list[dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError


class OSMMapProvider(MapProvider):
    """OSM Nominatim + Overpass + Open-Meteo + Wikipedia adapter with geocache & Nominatim rate-limit."""

    _rate_lock = threading.Lock()
    _last_nom_ts = 0.0

    def __init__(
        self,
        store: Any = None,
        http_get: Callable[..., Any] | None = None,
        http_post: Callable[..., Any] | None = None,
        rate_limit_sec: float = 1.1,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.store = store
        self.http_get = http_get or self._default_http_get
        self.http_post = http_post or self._default_http_post
        self.rate_limit_sec = max(0.0, float(rate_limit_sec))
        self.now_fn = now_fn

    def _now(self) -> float:
        return float(self.now_fn() if callable(self.now_fn) else time.time())

    @staticmethod
    def _default_http_get(url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
        import httpx

        hdrs = {"User-Agent": UA_STR}
        if headers:
            hdrs.update(headers)
        with httpx.Client(trust_env=False, timeout=float(timeout or 8.0)) as client:
            resp = client.get(url, params=params, headers=hdrs, timeout=float(timeout or 8.0))
            resp.raise_for_status()
            return resp.json()

    @staticmethod
    def _default_http_post(
        url: str,
        data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 8.0,
    ) -> Any:
        import httpx

        hdrs = {"User-Agent": UA_STR}
        if headers:
            hdrs.update(headers)
        with httpx.Client(trust_env=False, timeout=float(timeout or 8.0)) as client:
            resp = client.post(url, data=data, params=params, headers=hdrs, timeout=float(timeout or 8.0))
            resp.raise_for_status()
            return resp.json()

    # ------------------------------------------------------------------
    # Geocache helpers
    # ------------------------------------------------------------------

    def read_geocache(self, query_key: str, now: float | None = None, *, ignore_ttl: bool = False) -> dict[str, Any] | None:
        if self.store is None or not query_key:
            return None
        now_ts = float(now if now is not None else self._now())
        try:
            with self.store._lock:
                r = self.store._connect().execute(
                    "SELECT * FROM world_geocache WHERE query_key=?", (str(query_key),)
                ).fetchone()
            if r is None:
                return None
            d = dict(r)
            if not ignore_ttl and (now_ts - float(d.get("cached_at") or 0.0)) >= float(d.get("ttl_sec") or GEOCACHE_TTL_SEC):
                return None
            return d
        except Exception:
            return None

    def write_geocache(
        self,
        query_key: str,
        *,
        place_name: str,
        lat: float,
        lon: float,
        address_label: str = "",
        results: list[dict[str, Any]] | None = None,
        cached_at: float | None = None,
        ttl_sec: float = GEOCACHE_TTL_SEC,
        cultural: dict[str, Any] | None = None,
    ) -> None:
        if self.store is None or not query_key:
            return
        now_ts = float(cached_at if cached_at is not None else self._now())
        try:
            with self.store._lock:
                conn = self.store._connect()
                cult_json: str | None = None
                if cultural is not None:
                    cult_json = json.dumps(cultural, ensure_ascii=False)
                else:
                    old = conn.execute("SELECT cultural_json FROM world_geocache WHERE query_key=?", (query_key,)).fetchone()
                    if old is not None:
                        cult_json = str(old[0] or "{}")
                if cult_json is None:
                    cult_json = "{}"
                conn.execute(
                    """INSERT OR REPLACE INTO world_geocache
                       (query_key, place_name, lat, lon, address_label, cultural_json, raw_json, cached_at, ttl_sec)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        str(query_key), str(place_name or ""), float(lat or 0.0), float(lon or 0.0),
                        str(address_label or ""), cult_json,
                        json.dumps(list(results or []), ensure_ascii=False),
                        now_ts, float(ttl_sec),
                    ),
                )
        except Exception:
            pass

    def cache_cultural(self, query_key: str, cultural: dict[str, Any]) -> None:
        if self.store is None or not query_key or not isinstance(cultural, dict) or not cultural.get("summary"):
            return
        try:
            with self.store._lock:
                self.store._connect().execute(
                    "UPDATE world_geocache SET cultural_json=? WHERE query_key=?",
                    (json.dumps(dict(cultural), ensure_ascii=False), str(query_key)),
                )
        except Exception:
            pass

    def _throttle_nominatim(self) -> None:
        cls = type(self)
        with cls._rate_lock:
            if self.rate_limit_sec > 0 and cls._last_nom_ts > 0:
                elapsed = time.monotonic() - cls._last_nom_ts
                wait = self.rate_limit_sec - elapsed
                if wait > 0:
                    time.sleep(wait)
            cls._last_nom_ts = time.monotonic()

    # ------------------------------------------------------------------
    # Nominatim geocoding
    # ------------------------------------------------------------------

    def geocode(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        q = str(query or "").strip()
        if not q:
            return []
        key = norm_query(q)
        cached = self.read_geocache(key)
        if cached is not None:
            try:
                raw = json.loads(str(cached.get("raw_json") or "[]"))
                if isinstance(raw, list) and raw:
                    return [dict(x) for x in raw if isinstance(x, dict)]
            except Exception:
                pass
            # Also tolerate legacy/simplified cache rows that stored a single place on columns
            if cached.get("place_name") and cached.get("lat") is not None:
                return [{
                    "place_name": str(cached["place_name"]),
                    "address_label": str(cached.get("address_label") or cached["place_name"]),
                    "lat": float(cached["lat"]),
                    "lon": float(cached["lon"]),
                    "country_code": "",
                    "raw": {},
                }]

        self._throttle_nominatim()
        try:
            res = _call_http(
                self.http_get,
                NOMINATIM_URL,
                {
                    "params": {"q": q, "format": "jsonv2", "limit": int(limit), "accept-language": "zh-CN"},
                    "headers": {"User-Agent": UA_STR},
                    "timeout": 8.0,
                },
            )
            data, status = _unwrap_response(res)
            if status is not None and status >= 400:
                return []
            if isinstance(data, dict):
                items = data.get("results") or data.get("items") or []
            elif isinstance(data, list):
                items = data
            else:
                items = []
        except Exception:
            return []

        out: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                lat = float(it["lat"])
                lon = float(it["lon"])
            except Exception:
                continue
            disp = str(it.get("display_name") or "").strip()
            nm = str(it.get("name") or "").strip() or (disp.split(",")[0].strip() if disp else q)
            addr = it.get("address") if isinstance(it.get("address"), dict) else {}
            cc = str(addr.get("country_code") or it.get("country_code") or "").strip().lower()
            out.append({
                "place_name": nm or q,
                "address_label": disp or nm or q,
                "lat": lat,
                "lon": lon,
                "country_code": cc,
                "raw": it,
            })
        if out:
            self.write_geocache(
                key,
                place_name=str(out[0]["place_name"]),
                lat=float(out[0]["lat"]),
                lon=float(out[0]["lon"]),
                address_label=str(out[0]["address_label"]),
                results=out,
                cached_at=self._now(),
            )
        return out

    # ------------------------------------------------------------------
    # Overpass POIs
    # ------------------------------------------------------------------

    @staticmethod
    def classify_poi_kind(tags: dict[str, Any]) -> str:
        leisure = str(tags.get("leisure") or "").lower()
        natural = str(tags.get("natural") or "").lower()
        amenity = str(tags.get("amenity") or "").lower()
        tourism = str(tags.get("tourism") or "").lower()
        shop = str(tags.get("shop") or "").lower()
        if leisure == "park":
            return "park"
        if natural == "beach" or natural == "coastline":
            return "beach"
        if amenity == "cafe":
            return "cafe"
        if amenity in {"bakery"} or shop in {"bakery", "confectionery"}:
            return "bakery"
        if amenity in {"restaurant", "fast_food", "food_court", "bar", "pub"} or shop == "deli":
            return "food"
        if tourism == "museum":
            return "museum"
        if tourism == "viewpoint":
            return "viewpoint"
        if tourism in {"attraction", "artwork", "zoo", "theme_park", "aquarium"}:
            return "attraction"
        if tourism in {"hotel", "monument", "memorial", "castle"} or tags.get("historic"):
            return "landmark"
        return "landmark"

    def nearby_pois(self, lat: float, lon: float, radius_m: int = 1500, limit: int = 20) -> list[dict[str, Any]]:
        try:
            lat_f, lon_f = float(lat), float(lon)
            rad = max(100, int(radius_m))
            lim = max(1, min(50, int(limit)))
            ql = (
                f"[out:json][timeout:8]; ("
                f"nwr(around:{rad},{lat_f},{lon_f})[\"leisure\"=\"park\"]; "
                f"nwr(around:{rad},{lat_f},{lon_f})[\"natural\"=\"beach\"]; "
                f"nwr(around:{rad},{lat_f},{lon_f})[\"amenity\"~\"^(cafe|restaurant|fast_food)$\"]; "
                f"nwr(around:{rad},{lat_f},{lon_f})[\"tourism\"~\"^(attraction|viewpoint|museum)$\"];"
                f"); out center tags {lim};"
            )
            res = _call_http(
                self.http_post,
                OVERPASS_URL,
                {
                    "data": {"data": ql},
                    "headers": {"User-Agent": UA_STR},
                    "timeout": 8.0,
                },
            )
            data, status = _unwrap_response(res)
            if status is not None and status >= 400 or not isinstance(data, dict):
                return []
            elements = data.get("elements") or []
            if not isinstance(elements, list):
                return []

            cos_lat = max(0.2, math.cos(math.radians(lat_f)))
            candidates: list[tuple[float, str, dict[str, Any]]] = []
            seen_names: set[str] = set()
            for idx, el in enumerate(elements):
                if not isinstance(el, dict):
                    continue
                tags = el.get("tags") if isinstance(el.get("tags"), dict) else {}
                name = str(tags.get("name") or "").strip()
                if not name or name in seen_names:
                    continue
                center = el.get("center") if isinstance(el.get("center"), dict) else {}
                try:
                    plat = float(el.get("lat") if el.get("lat") is not None else center.get("lat"))
                    plon = float(el.get("lon") if el.get("lon") is not None else center.get("lon"))
                except Exception:
                    continue
                seen_names.add(name)
                kind = self.classify_poi_kind(tags)
                poi_id = f"{el.get('type') or 'node'}:{el.get('id')}" if el.get("id") is not None else f"poi_{idx}_{abs(int(plat * 1000))}"
                dist2 = (plat - lat_f) ** 2 + ((plon - lon_f) * cos_lat) ** 2
                poi = {
                    "poi_id": str(poi_id),
                    "name": name,
                    "kind": kind,
                    "lat": round(plat, 6),
                    "lon": round(plon, 6),
                }
                candidates.append((dist2, name, poi))
            candidates.sort(key=lambda t: (t[0], t[1]))
            return [p for _, _, p in candidates[:lim]]
        except Exception:
            return []

    # ------------------------------------------------------------------
    # Wikipedia summary (cached in world_geocache.cultural_json)
    # ------------------------------------------------------------------

    def fetch_wikipedia_summary(self, title: str, query_key: str = "") -> dict[str, Any]:
        t = str(title or "").strip()
        if not t:
            return {}
        if query_key:
            cached_row = self.read_geocache(query_key)
            if cached_row is not None:
                try:
                    cult = json.loads(str(cached_row.get("cultural_json") or "{}"))
                    if isinstance(cult, dict) and str(cult.get("summary") or "").strip():
                        return {"title": str(cult.get("title") or t), "summary": str(cult["summary"])[:300]}
                except Exception:
                    pass
        try:
            url = WIKIPEDIA_SUMMARY_URL + urllib.parse.quote(t, safe="")
            res = _call_http(
                self.http_get,
                url,
                {
                    "headers": {"User-Agent": UA_STR, "Accept": "application/json"},
                    "timeout": 6.0,
                },
            )
            data, status = _unwrap_response(res)
            if status is not None and status >= 400:
                return {}
            if not isinstance(data, dict):
                return {}
            if str(data.get("type") or "").startswith("https://mediawiki.org/wiki/Rest_API#") and "missingtitle" in str(data.get("title") or "").lower():
                return {}
            summary = str(data.get("extract") or "").strip()[:300]
            if not summary:
                return {}
            out = {"title": str(data.get("title") or t), "summary": summary}
            if query_key:
                self.cache_cultural(query_key, out)
            return out
        except Exception:
            return {}

    # ------------------------------------------------------------------
    # Open-Meteo weather (destination-local; independent from home weather_cache_json)
    # ------------------------------------------------------------------

    def fetch_weather(
        self,
        lat: float,
        lon: float,
        city_label: str = "",
        now: float | None = None,
        timeout: float = 8.0,
    ) -> dict[str, Any]:
        now_ts = float(now if now is not None else self._now())
        try:
            lat_f, lon_f = float(lat), float(lon)
        except Exception:
            return {}
        try:
            res = _call_http(
                self.http_get,
                OPEN_METEO_URL,
                {
                    "params": {
                        "latitude": round(lat_f, 4),
                        "longitude": round(lon_f, 4),
                        "current": "temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m,is_day",
                        "daily": "sunrise,sunset",
                        "timezone": "auto",
                        "forecast_days": 1,
                    },
                    "headers": {"User-Agent": UA_STR},
                    "timeout": float(timeout or 8.0),
                },
            )
            data, status = _unwrap_response(res)
            if status is not None and status >= 400:
                return {}
            if isinstance(data, dict) and isinstance(data.get("current"), dict):
                from .weather_engine import WMO_CODE_ZH, infer_weather_kind

                cur = data["current"]
                temp_raw = cur.get("temperature_2m")
                if temp_raw is None:
                    return {}
                temp_c = round(float(temp_raw), 1)
                wmo = int(cur.get("weather_code", 0) or 0)
                label, rain_snow = WMO_CODE_ZH.get(wmo, ("微风多云", float(cur.get("precipitation", 0.0) or 0.0) > 0.1))
                kind = infer_weather_kind(label, bool(rain_snow), wmo_code=wmo)
                out: dict[str, Any] = {
                    "temp_c": temp_c,
                    "weather_label": str(label),
                    "kind": str(kind),
                    "_fetched_at": now_ts,
                }
                app_raw = cur.get("apparent_temperature")
                if app_raw is not None:
                    out["apparent_temp_c"] = round(float(app_raw), 1)
                daily = data.get("daily") if isinstance(data.get("daily"), dict) else {}
                sr_list = daily.get("sunrise") or []
                ss_list = daily.get("sunset") or []
                sr_h = _parse_hhmm_h(sr_list[0] if sr_list else None)
                ss_h = _parse_hhmm_h(ss_list[0] if ss_list else None)
                if sr_h is not None:
                    out["sunrise_hour"] = sr_h
                if ss_h is not None:
                    out["sunset_hour"] = ss_h
                if data.get("timezone"):
                    out["timezone"] = str(data["timezone"])
                if data.get("utc_offset_seconds") is not None:
                    out["utc_offset_sec"] = int(data["utc_offset_seconds"])
                return out
            return normalize_weather_dict(data, now=now_ts)
        except Exception:
            return {}
