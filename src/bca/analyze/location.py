"""IP 属地归一化：'浙江' -> 中国地图的 '浙江省'，'美国' -> 世界地图的 'United States'。

B 站的 location 是评论发送时的省级/国家级归属，不是精确 IP。
"""

from __future__ import annotations

# short name -> (display short name, ECharts China map name)
_PROVINCE_LIST = [
    ("北京", "北京市"),
    ("天津", "天津市"),
    ("河北", "河北省"),
    ("山西", "山西省"),
    ("内蒙古", "内蒙古自治区"),
    ("辽宁", "辽宁省"),
    ("吉林", "吉林省"),
    ("黑龙江", "黑龙江省"),
    ("上海", "上海市"),
    ("江苏", "江苏省"),
    ("浙江", "浙江省"),
    ("安徽", "安徽省"),
    ("福建", "福建省"),
    ("江西", "江西省"),
    ("山东", "山东省"),
    ("河南", "河南省"),
    ("湖北", "湖北省"),
    ("湖南", "湖南省"),
    ("广东", "广东省"),
    ("广西", "广西壮族自治区"),
    ("海南", "海南省"),
    ("重庆", "重庆市"),
    ("四川", "四川省"),
    ("贵州", "贵州省"),
    ("云南", "云南省"),
    ("西藏", "西藏自治区"),
    ("陕西", "陕西省"),
    ("甘肃", "甘肃省"),
    ("青海", "青海省"),
    ("宁夏", "宁夏回族自治区"),
    ("新疆", "新疆维吾尔自治区"),
    ("台湾", "台湾省"),
    ("香港", "香港特别行政区"),
    ("澳门", "澳门特别行政区"),
]

PROVINCES: dict[str, tuple[str, str]] = {}
for _short, _map_name in _PROVINCE_LIST:
    PROVINCES[_short] = (_short, _map_name)
    PROVINCES[_map_name] = (_short, _map_name)
PROVINCES["中国香港"] = ("香港", "香港特别行政区")
PROVINCES["中国澳门"] = ("澳门", "澳门特别行政区")
PROVINCES["中国台湾"] = ("台湾", "台湾省")

# Chinese country name -> ECharts world map feature name.
COUNTRIES: dict[str, str] = {
    "美国": "United States",
    "日本": "Japan",
    "韩国": "Korea",
    "朝鲜": "Dem. Rep. Korea",
    "英国": "United Kingdom",
    "法国": "France",
    "德国": "Germany",
    "意大利": "Italy",
    "西班牙": "Spain",
    "葡萄牙": "Portugal",
    "荷兰": "Netherlands",
    "比利时": "Belgium",
    "瑞士": "Switzerland",
    "瑞典": "Sweden",
    "挪威": "Norway",
    "丹麦": "Denmark",
    "芬兰": "Finland",
    "波兰": "Poland",
    "俄罗斯": "Russia",
    "乌克兰": "Ukraine",
    "土耳其": "Turkey",
    "以色列": "Israel",
    "沙特阿拉伯": "Saudi Arabia",
    "阿联酋": "United Arab Emirates",
    "卡塔尔": "Qatar",
    "印度": "India",
    "巴基斯坦": "Pakistan",
    "孟加拉国": "Bangladesh",
    "斯里兰卡": "Sri Lanka",
    "尼泊尔": "Nepal",
    "泰国": "Thailand",
    "越南": "Vietnam",
    "老挝": "Laos",
    "柬埔寨": "Cambodia",
    "缅甸": "Myanmar",
    "马来西亚": "Malaysia",
    "新加坡": "Singapore",
    "印度尼西亚": "Indonesia",
    "菲律宾": "Philippines",
    "澳大利亚": "Australia",
    "新西兰": "New Zealand",
    "加拿大": "Canada",
    "墨西哥": "Mexico",
    "巴西": "Brazil",
    "阿根廷": "Argentina",
    "智利": "Chile",
    "秘鲁": "Peru",
    "哥伦比亚": "Colombia",
    "南非": "South Africa",
    "埃及": "Egypt",
    "尼日利亚": "Nigeria",
    "肯尼亚": "Kenya",
    "摩洛哥": "Morocco",
    "哈萨克斯坦": "Kazakhstan",
    "蒙古": "Mongolia",
}

UNKNOWN_LOCATIONS = {"", "未知", "其他", "保密", "无", "未知属地"}


def classify_location(raw: str | None) -> tuple[str, str, str | None] | None:
    """Return (kind, zh_name, map_name).

    kind is one of: province, country, china_unknown.
    Returns None for missing/unknown values.
    """
    if not raw:
        return None
    value = raw.strip()
    if value in UNKNOWN_LOCATIONS:
        return None

    if value in PROVINCES:
        short, map_name = PROVINCES[value]
        return "province", short, map_name

    if value in COUNTRIES:
        return "country", value, COUNTRIES[value]

    if value == "中国":
        return "china_unknown", "中国", None

    # Some payloads may include a suffix such as "省"/"市" variants we did not
    # enumerate; try a light normalization before giving up.
    stripped = value.removesuffix("特别行政区").removesuffix("自治区").removesuffix("省").removesuffix("市")
    if stripped in PROVINCES:
        short, map_name = PROVINCES[stripped]
        return "province", short, map_name

    return None


def world_data_country_names() -> set[str]:
    return set(COUNTRIES.values())
