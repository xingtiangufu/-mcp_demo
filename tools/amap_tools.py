import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv


_BASE = Path(__file__).resolve().parent.parent
_ENV_PATH = _BASE / ".env"

_LOCATION_ALIASES = {
    "我家": "HOME_ADDRESS",
    "家": "HOME_ADDRESS",
    "家里": "HOME_ADDRESS",
    "公司": "COMPANY_ADDRESS",
    "单位": "COMPANY_ADDRESS",
    "学校": "SCHOOL_ADDRESS",
    "学校里": "SCHOOL_ADDRESS",
}


def _reload_runtime_env() -> None:
    load_dotenv(_ENV_PATH, override=True)


def _get_amap_key() -> str:
    _reload_runtime_env()
    return os.getenv("AMAP_KEY", "").strip()


def _get_location_alias(text: str) -> str:
    _reload_runtime_env()
    env_key = _LOCATION_ALIASES.get(str(text or "").strip())
    if not env_key:
        return ""
    return os.getenv(env_key, "").strip()


def _is_known_alias(text: str) -> bool:
    return str(text or "").strip() in _LOCATION_ALIASES


def _best_city_value(geo: dict | None) -> str:
    if not isinstance(geo, dict):
        return ""
    for key in ("citycode", "adcode", "city", "province"):
        value = geo.get(key)
        if isinstance(value, list):
            value = next((item for item in value if item), "")
        if value:
            return str(value).strip()
    return ""


def _amap_get(path: str, params: dict) -> dict:
    key = _get_amap_key()
    if not key:
        raise RuntimeError("AMAP_KEY 未配置，请先在 .env 中填写高德 Web 服务 Key。")
    query = dict(params)
    query["key"] = key
    encoded = urllib.parse.urlencode(query)
    url = f"https://restapi.amap.com{path}?{encoded}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if str(data.get("status")) != "1":
        raise RuntimeError(data.get("info") or data.get("errmsg") or "高德接口调用失败")
    return data


def _is_lnglat(value: str) -> bool:
    parts = [part.strip() for part in str(value or "").split(",")]
    if len(parts) != 2:
        return False
    try:
        float(parts[0])
        float(parts[1])
        return True
    except Exception:
        return False


def _normalize_location_text(text: str) -> str:
    raw = str(text or "").strip()
    alias = _get_location_alias(raw)
    if alias:
        return alias
    if _is_known_alias(raw):
        raise RuntimeError(f"常用地点“{raw}”尚未配置，请先告诉我这个地点的具体地址，或直接说你的出发地。")
    return raw


def _geocode_raw(address: str, city: str = "") -> dict:
    normalized = _normalize_location_text(address)
    data = _amap_get("/v3/geocode/geo", {"address": normalized, "city": city})
    geocodes = data.get("geocodes") or []
    if not geocodes:
        raise RuntimeError(f"未找到地点：{address}")
    return geocodes[0]


def _resolve_location(text: str, city: str = "") -> tuple[str, dict | None]:
    raw = _normalize_location_text(text)
    if _is_lnglat(raw):
        return raw, None
    geocode = _geocode_raw(raw, city)
    return str(geocode.get("location", "")).strip(), geocode


def _format_distance(value: str) -> str:
    try:
        meters = int(float(value or 0))
    except Exception:
        return str(value or "")
    if meters >= 1000:
        return f"{meters / 1000:.1f} 公里"
    return f"{meters} 米"


def _format_duration(value: str) -> str:
    try:
        seconds = int(float(value or 0))
    except Exception:
        return str(value or "")
    if seconds < 60:
        return f"{seconds} 秒"
    minutes = seconds // 60
    hours = minutes // 60
    minutes = minutes % 60
    if hours:
        return f"{hours} 小时 {minutes} 分钟"
    return f"{minutes} 分钟"


def _extract_food_keyword(preference: str) -> str:
    text = str(preference or "").strip()
    if not text:
        return ""
    aliases = {
        "咖啡店": "咖啡",
        "咖啡馆": "咖啡",
        "奶茶店": "奶茶",
        "甜品店": "甜品",
        "饭店": "餐厅",
        "馆子": "餐厅",
        "简餐": "快餐",
    }
    for alias, keyword in aliases.items():
        if alias in text:
            return keyword
    known_keywords = [
        "火锅", "烧烤", "烤肉", "麻辣烫", "冒菜", "串串", "日料", "寿司",
        "韩餐", "西餐", "咖啡", "奶茶", "甜品", "面", "米线", "快餐",
        "炒菜", "川菜", "湘菜", "粤菜", "东北菜", "小吃", "自助", "披萨",
        "汉堡", "炸鸡", "食堂",
    ]
    for keyword in known_keywords:
        if keyword in text:
            return keyword
    return text.split()[0] if text.split() else text


def _food_category_matches(poi: dict, keyword: str) -> bool:
    normalized = _extract_food_keyword(keyword)
    if not normalized:
        return True
    haystack = " ".join(
        str(poi.get(field) or "")
        for field in ("name", "type", "address", "tag")
    )
    category_groups = {
        "咖啡": ("咖啡", "咖啡厅", "咖啡馆", "coffee"),
        "奶茶": ("奶茶", "茶饮", "饮品", "饮料", "咖啡厅"),
        "甜品": ("甜品", "蛋糕", "面包", "烘焙", "糕点"),
        "餐厅": ("餐厅", "中餐", "饭店", "餐饮", "美食", "快餐"),
        "火锅": ("火锅",),
        "烧烤": ("烧烤", "烤肉"),
        "烤肉": ("烤肉", "烧烤"),
        "日料": ("日本料理", "日料", "寿司"),
        "寿司": ("寿司", "日本料理", "日料"),
        "韩餐": ("韩国料理", "韩餐"),
        "西餐": ("西餐", "披萨", "牛排"),
        "快餐": ("快餐", "简餐", "汉堡", "炸鸡"),
        "小吃": ("小吃",),
        "食堂": ("食堂",),
    }
    needles = category_groups.get(normalized, (normalized,))
    return any(needle and needle.lower() in haystack.lower() for needle in needles)


def amap_geocode(address: str, city: str = "") -> str:
    try:
        geo = _geocode_raw(address, city)
        return "\n".join(
            [
                f"地址：{geo.get('formatted_address') or _normalize_location_text(address)}",
                f"坐标：{geo.get('location', '')}",
                f"省份：{geo.get('province', '')}",
                f"城市：{geo.get('city', '')}",
                f"区县：{geo.get('district', '')}",
                f"行政区编码：{geo.get('adcode', '')}",
                f"匹配等级：{geo.get('level', '')}",
            ]
        )
    except Exception as e:
        return f"高德地理编码失败：{e}"


def amap_regeocode(location: str) -> str:
    try:
        data = _amap_get("/v3/geocode/regeo", {"location": location, "extensions": "base"})
        regeocode = data.get("regeocode") or {}
        comp = regeocode.get("addressComponent") or {}
        return "\n".join(
            [
                f"格式化地址：{regeocode.get('formatted_address', '')}",
                f"国家：{comp.get('country', '')}",
                f"省份：{comp.get('province', '')}",
                f"城市：{comp.get('city', '')}",
                f"区县：{comp.get('district', '')}",
                f"乡镇：{comp.get('township', '')}",
                f"行政区编码：{comp.get('adcode', '')}",
            ]
        )
    except Exception as e:
        return f"高德逆地理编码失败：{e}"


def amap_weather(city_or_adcode: str) -> str:
    try:
        city_arg = _normalize_location_text(city_or_adcode)
        if not city_arg:
            raise RuntimeError("缺少城市名称或 adcode")
        city = city_arg
        if not city_arg.isdigit():
            geo = _geocode_raw(city_arg)
            city = str(geo.get("adcode", "")).strip() or city_arg
        data = _amap_get("/v3/weather/weatherInfo", {"city": city, "extensions": "base"})
        lives = data.get("lives") or []
        if not lives:
            raise RuntimeError(f"未找到天气信息：{city_or_adcode}")
        item = lives[0]
        return "\n".join(
            [
                f"城市：{item.get('province', '')} {item.get('city', '')}",
                f"天气：{item.get('weather', '')}",
                f"温度：{item.get('temperature', '')}°C",
                f"风向：{item.get('winddirection', '')}",
                f"风力：{item.get('windpower', '')}",
                f"湿度：{item.get('humidity', '')}",
                f"发布时间：{item.get('reporttime', '')}",
            ]
        )
    except Exception as e:
        return f"高德天气查询失败：{e}"


def amap_nearby_food_search(location: str, preference: str = "", radius: int = 1500) -> str:
    """
    Search nearby restaurants and shopping malls using Amap Around Search.
    Returns a compact structured list that can be combined with web_search.
    """
    try:
        normalized_location = _normalize_location_text(location)
        lnglat, geo = _resolve_location(normalized_location)
        try:
            radius_meters = int(radius)
        except Exception:
            radius_meters = 1500
        radius_meters = max(100, min(radius_meters, 50000))
        around_params = {
            "location": lnglat,
            "radius": radius_meters,
            "types": "050000|060000",
            "offset": 10,
            "page": 1,
            "extensions": "all",
            "sortrule": "distance",
        }
        keyword = _extract_food_keyword(preference)
        if keyword:
            around_params["keywords"] = keyword

        data = _amap_get("/v3/place/around", around_params)
        pois = data.get("pois") or []
        if not pois and keyword and keyword != str(preference or "").strip():
            around_params["keywords"] = str(preference or "").strip()
            data = _amap_get("/v3/place/around", around_params)
            pois = data.get("pois") or []
        if not pois and keyword:
            around_params.pop("keywords", None)
            data = _amap_get("/v3/place/around", around_params)
            pois = data.get("pois") or []
        if keyword:
            filtered_pois = [poi for poi in pois if _food_category_matches(poi, keyword)]
            if filtered_pois:
                pois = filtered_pois
        if not pois:
            raise RuntimeError(f"未找到 {location} 附近 {radius_meters} 米内匹配“{keyword or preference or '餐饮/商场'}”的地点")

        lines = [
            f"位置：{normalized_location}",
            f"坐标：{lnglat}",
            f"范围：附近 {radius_meters} 米",
        ]
        if preference:
            lines.append(f"用户偏好：{preference}")
        if keyword:
            lines.append(f"品类过滤：{keyword}")
        formatted_address = (geo or {}).get("formatted_address")
        if formatted_address:
            lines.append(f"高德识别地址：{formatted_address}")
        lines.append("附近餐饮/商场候选：")

        for idx, poi in enumerate(pois[:8], start=1):
            biz_ext = poi.get("biz_ext") if isinstance(poi.get("biz_ext"), dict) else {}
            rating = biz_ext.get("rating") or poi.get("rating") or "暂无"
            cost = biz_ext.get("cost") or ""
            category = poi.get("type") or "未知类别"
            distance = _format_distance(poi.get("distance", ""))
            address = poi.get("address") or "暂无地址"
            name = poi.get("name") or "未命名地点"
            line = f"{idx}. {name} | {category} | 距离 {distance} | 评分 {rating}"
            if cost:
                line += f" | 人均/参考 {cost}"
            line += f" | 地址：{address}"
            lines.append(line)

        return "\n".join(lines)
    except Exception as e:
        return f"高德附近餐饮搜索失败：{e}"


def amap_route_plan(origin: str, destination: str, mode: str = "transit", city: str = "") -> str:
    try:
        normalized_mode = str(mode or "transit").strip().lower()
        origin_label = _normalize_location_text(origin)
        destination_label = _normalize_location_text(destination)
        origin_location, origin_geo = _resolve_location(origin, city)
        destination_location, destination_geo = _resolve_location(destination, city)

        if normalized_mode == "walking":
            data = _amap_get(
                "/v3/direction/walking",
                {"origin": origin_location, "destination": destination_location},
            )
            route = data.get("route") or {}
            paths = route.get("paths") or []
            if not paths:
                raise RuntimeError("未获取到步行路线")
            path = paths[0]
            steps = path.get("steps") or []
            lines = [
                "出行方式：步行",
                f"起点：{origin_label}",
                f"终点：{destination_label}",
                f"距离：{_format_distance(path.get('distance', ''))}",
                f"预计耗时：{_format_duration(path.get('duration', ''))}",
                "路线步骤：",
            ]
            for idx, step in enumerate(steps[:10], start=1):
                lines.append(f"{idx}. {step.get('instruction', '')}")
            return "\n".join(lines)

        if normalized_mode == "driving":
            data = _amap_get(
                "/v3/direction/driving",
                {"origin": origin_location, "destination": destination_location, "extensions": "base"},
            )
            route = data.get("route") or {}
            paths = route.get("paths") or []
            if not paths:
                raise RuntimeError("未获取到驾车路线")
            path = paths[0]
            steps = path.get("steps") or []
            lines = [
                "出行方式：驾车",
                f"起点：{origin_label}",
                f"终点：{destination_label}",
                f"距离：{_format_distance(path.get('distance', ''))}",
                f"预计耗时：{_format_duration(path.get('duration', ''))}",
            ]
            taxi_cost = route.get("taxi_cost")
            if taxi_cost not in (None, ""):
                lines.append(f"打车预估：约 {taxi_cost} 元")
            lines.append("路线步骤：")
            for idx, step in enumerate(steps[:10], start=1):
                lines.append(f"{idx}. {step.get('instruction', '')}")
            return "\n".join(lines)

        resolved_city = str(city or "").strip()
        if not resolved_city:
            resolved_city = _best_city_value(origin_geo) or _best_city_value(destination_geo)
        if not resolved_city:
            raise RuntimeError("公交规划需要提供 city，或起终点能解析出城市。")

        data = _amap_get(
            "/v3/direction/transit/integrated",
            {
                "origin": origin_location,
                "destination": destination_location,
                "city": resolved_city,
                "strategy": 0,
                "nightflag": 1,
            },
        )
        route = data.get("route") or {}
        transits = route.get("transits") or []
        if not transits:
            raise RuntimeError("未获取到公交路线")

        transit = transits[0]
        segments = transit.get("segments") or []
        lines = [
            "出行方式：公交 / 地铁",
            f"起点：{origin_label}",
            f"终点：{destination_label}",
            f"城市：{resolved_city}",
            f"距离：{_format_distance(transit.get('distance', ''))}",
            f"预计耗时：{_format_duration(transit.get('duration', ''))}",
            f"预计费用：{transit.get('cost', '')} 元",
            "路线步骤：",
        ]

        step_no = 1
        for segment in segments[:10]:
            walking = segment.get("walking") or {}
            for step in (walking.get("steps") or [])[:3]:
                instruction = step.get("instruction", "")
                if instruction:
                    lines.append(f"{step_no}. 步行：{instruction}")
                    step_no += 1

            bus = segment.get("bus") or {}
            for busline in (bus.get("buslines") or [])[:2]:
                departure_stop = (busline.get("departure_stop") or {}).get("name", "")
                arrival_stop = (busline.get("arrival_stop") or {}).get("name", "")
                via_num = busline.get("via_num", "")
                lines.append(
                    f"{step_no}. 乘坐：{busline.get('name', '')}，从 {departure_stop} 上车，到 {arrival_stop} 下车，经过 {via_num} 站"
                )
                step_no += 1

            railway = segment.get("railway") or {}
            if railway.get("name"):
                departure_stop = (railway.get("departure_stop") or {}).get("name", "")
                arrival_stop = (railway.get("arrival_stop") or {}).get("name", "")
                lines.append(
                    f"{step_no}. 轨道交通：{railway.get('name', '')}，从 {departure_stop} 上车，到 {arrival_stop} 下车"
                )
                step_no += 1

        return "\n".join(lines)
    except Exception as e:
        message = str(e or "").strip()
        if "10013" in message or "访问套接字" in message:
            return (
                "高德路线规划暂时不可用：当前环境的网络访问被拦住了，没法直接连到高德接口。\n"
                f"起点：{origin}\n"
                f"终点：{destination}\n"
                "我可以改成更稳的方式继续帮你：\n"
                "1. 先按你的话意给你一个温和兜底回复，并确认你是不是想查公交/地铁/打车路线。\n"
                "2. 你直接告诉我准确出发地，我继续做地点识别和路线意图确认。\n"
                "3. 我改成打开浏览器搜索路线页给你看。"
            )
        if "ENGINE_RESPONSE_DATA_ERROR" in message or "INVALID_PARAMS" in message:
            return (
                "高德路线规划这次没有稳定返回可用路线，我先不直接把底层报错抛给你。\n"
                f"起点：{origin}\n"
                f"终点：{destination}\n"
                "更像是地点解析或公交规划接口这一步没有对上。你可以这样继续：\n"
                "1. 直接告诉我更完整的出发地和目的地地址。\n"
                "2. 告诉我是想查公交/地铁、打车还是步行。\n"
                "3. 我先只帮你确认地点识别结果，再继续规划。"
            )
        if "常用地点" in message and "尚未配置" in message:
            return (
                f"路线规划先停在这里了：{message}\n"
                "你直接告诉我这个地点的详细地址，或者去 `.env` 把 HOME_ADDRESS / COMPANY_ADDRESS / SCHOOL_ADDRESS 配好，"
                "后面我就能直接按常用地点帮你走路线。"
            )
        return f"高德路线规划失败：{message}"


AVAILABLE_TOOLS = {
    "amap_geocode": amap_geocode,
    "amap_regeocode": amap_regeocode,
    "amap_weather": amap_weather,
    "amap_nearby_food_search": amap_nearby_food_search,
    "amap_route_plan": amap_route_plan,
}


TOOL_LABELS = {
    "amap_geocode": ("🗺️", "正在查询地点坐标"),
    "amap_regeocode": ("📍", "正在解析地理位置"),
    "amap_weather": ("🌦️", "正在查询天气"),
    "amap_nearby_food_search": ("🍜", "正在搜索附近餐饮与商场"),
    "amap_route_plan": ("🧭", "正在规划路线"),
}


TOOLS_DEFINITION = [
    {
        "type": "function",
        "function": {
            "name": "amap_geocode",
            "description": "使用高德地图把地址或地点名称转换为经纬度、行政区和标准地址。",
            "parameters": {
                "type": "object",
                "properties": {
                    "address": {"type": "string", "description": "要查询的地点名称或地址，例如上海虹桥火车站"},
                    "city": {"type": "string", "description": "可选，城市名称，用于提高匹配精度"},
                },
                "required": ["address"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_regeocode",
            "description": "使用高德地图把经纬度坐标解析为详细地址和行政区信息。",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "经纬度坐标，格式为 lng,lat"},
                },
                "required": ["location"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_weather",
            "description": "查询城市当前天气，可传城市名称或 adcode，也支持我家/公司/学校等常用地点别名。",
            "parameters": {
                "type": "object",
                "properties": {
                    "city_or_adcode": {"type": "string", "description": "城市名称、adcode 或常用地点别名"},
                },
                "required": ["city_or_adcode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_nearby_food_search",
            "description": "使用高德地图搜索某个地点附近 1500 米内的餐饮店、商场和美食相关候选点，适合回答附近吃什么、附近有什么商场或馆子。",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "地点名称、地址或常用地点别名，例如北京信息科技大学"},
                    "preference": {"type": "string", "description": "可选，用户口味或餐饮偏好，例如火锅、烧烤、咖啡、日料、性价比"},
                    "radius": {"type": "integer", "description": "可选，搜索半径，单位米，默认 1500，最大 50000"},
                },
                "required": ["location"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "amap_route_plan",
            "description": "使用高德地图规划从起点到终点的路线，支持 transit、walking、driving，也支持我家/公司/学校等常用地点别名。",
            "parameters": {
                "type": "object",
                "properties": {
                    "origin": {"type": "string", "description": "起点地址、地点名、经纬度或常用地点别名"},
                    "destination": {"type": "string", "description": "终点地址、地点名、经纬度或常用地点别名"},
                    "mode": {"type": "string", "description": "路线模式：transit、walking、driving", "default": "transit"},
                    "city": {"type": "string", "description": "可选，公交规划时的城市名称，例如上海"},
                },
                "required": ["origin", "destination"],
            },
        },
    },
]
