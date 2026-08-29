```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
微信公众号天气推送
==================================================

功能：
1. 获取指定城市当天的天气
2. 获取每日寄语
3. 获取微信公众号 access_token
4. 发送微信公众号模板消息

适用于：
    GitHub Actions

默认城市：
    吉安

默认时区：
    Asia/Shanghai

必需环境变量：
    APP_ID
    APP_SECRET
    OPEN_ID
    TEMPLATE_ID

可选环境变量：
    CITY

模板字段默认：
    date
    region
    weather
    temp
    wind_dir
    today_note
"""


from __future__ import annotations

import argparse
import datetime as datetime_module
import logging
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from zoneinfo import ZoneInfo


# ============================================================
# 基础配置
# ============================================================

APP_NAME = "微信天气推送"

DEFAULT_CITY = "吉安"
DEFAULT_TIMEZONE = "Asia/Shanghai"

REQUEST_TIMEOUT = 15
INSPIRATION_TIMEOUT = 8

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)


# ============================================================
# 微信接口
# ============================================================

WECHAT_TOKEN_URL = (
    "https://api.weixin.qq.com/cgi-bin/token"
)

WECHAT_TEMPLATE_SEND_URL = (
    "https://api.weixin.qq.com/cgi-bin/message/template/send"
)


# ============================================================
# 每日寄语接口
# ============================================================

INSPIRATION_URL = (
    "https://api.lovelive.tools/api/SweetNothings/Serialization/Json"
)

DEFAULT_INSPIRATION = (
    "愿你的一天充满阳光和微笑！"
)


# ============================================================
# 中国天气网
# ============================================================

# 吉安目前有独立城市页面。
# 中国天气网当前页面可以确认吉安属于江西，
# 并提供吉安及下属地区的城市预报列表。
WEATHER_CITY_URLS = {
    "吉安": "https://jx.weather.com.cn/jian/index.shtml",
    "南昌": "https://jx.weather.com.cn/nanchang/index.shtml",
    "九江": "https://jx.weather.com.cn/jiujiang/index.shtml",
    "上饶": "https://jx.weather.com.cn/shangrao/index.shtml",
    "抚州": "https://jx.weather.com.cn/fuzhou/index.shtml",
    "宜春": "https://jx.weather.com.cn/yichun/index.shtml",
    "赣州": "https://jx.weather.com.cn/ganzhou/index.shtml",
    "景德镇": "https://jx.weather.com.cn/jingdezhen/index.shtml",
    "萍乡": "https://jx.weather.com.cn/pingxiang/index.shtml",
    "新余": "https://jx.weather.com.cn/xinyu/index.shtml",
    "鹰潭": "https://jx.weather.com.cn/yingtan/index.shtml",
}

# 如果以后增加城市，可以继续在这里添加。
#
# 例如：
#
# "北京": "https://www.weather.com.cn/weather1d/101010100.shtml"


# ============================================================
# 日志
# ============================================================

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger(APP_NAME)


# ============================================================
# 数据结构
# ============================================================

@dataclass
class Config:
    """程序配置。"""

    app_id: str
    app_secret: str
    open_id: str
    template_id: str

    city: str
    timezone: str

    date_field: str
    region_field: str
    weather_field: str
    temp_field: str
    wind_field: str
    note_field: str

    @classmethod
    def from_environment(cls) -> "Config":
        """从环境变量读取配置。"""

        return cls(
            app_id=os.getenv("APP_ID", "").strip(),
            app_secret=os.getenv("APP_SECRET", "").strip(),
            open_id=os.getenv("OPEN_ID", "").strip(),
            template_id=os.getenv("TEMPLATE_ID", "").strip(),

            city=(
                os.getenv("CITY", DEFAULT_CITY).strip()
                or DEFAULT_CITY
            ),

            timezone=(
                os.getenv("TZ", DEFAULT_TIMEZONE).strip()
                or DEFAULT_TIMEZONE
            ),

            # 微信模板字段
            date_field=(
                os.getenv("DATE_FIELD", "date").strip()
            ),

            region_field=(
                os.getenv("REGION_FIELD", "region").strip()
            ),

            weather_field=(
                os.getenv("WEATHER_FIELD", "weather").strip()
            ),

            temp_field=(
                os.getenv("TEMP_FIELD", "temp").strip()
            ),

            wind_field=(
                os.getenv("WIND_FIELD", "wind_dir").strip()
            ),

            note_field=(
                os.getenv("NOTE_FIELD", "today_note").strip()
            ),
        )

    def validate(self) -> None:
        """检查配置。"""

        missing = []

        if not self.app_id:
            missing.append("APP_ID")

        if not self.app_secret:
            missing.append("APP_SECRET")

        if not self.open_id:
            missing.append("OPEN_ID")

        if not self.template_id:
            missing.append("TEMPLATE_ID")

        if missing:
            raise ValueError(
                "缺少必要的 GitHub Secrets："
                + ", ".join(missing)
            )

        try:
            ZoneInfo(self.timezone)
        except Exception as exc:
            raise ValueError(
                f"无效时区：{self.timezone}"
            ) from exc


@dataclass
class WeatherData:
    """天气数据。"""

    city: str
    date: datetime_module.date

    weather: str
    high_temperature: str
    low_temperature: str

    wind_day: str
    wind_night: str

    @property
    def temperature(self) -> str:
        """生成温度范围。"""

        high = self.high_temperature
        low = self.low_temperature

        if high != "-" and low != "-":
            return f"{low}~{high}℃"

        if high != "-":
            return f"{high}℃"

        if low != "-":
            return f"{low}℃"

        return "暂无"

    @property
    def wind(self) -> str:
        """生成风力信息。"""

        if self.wind_day not in ("", "-", "--"):
            return self.wind_day

        if self.wind_night not in ("", "-", "--"):
            return self.wind_night

        return "暂无"


# ============================================================
# 工具函数
# ============================================================

def clean_text(value: str) -> str:
    """清洗文本。"""

    if value is None:
        return ""

    value = value.replace("\xa0", " ")
    value = value.replace("\u3000", " ")

    return re.sub(
        r"\s+",
        " ",
        value,
    ).strip()


def normalize_city(city: str) -> str:
    """标准化城市名称。"""

    city = clean_text(city)

    suffixes = (
        "特别行政区",
        "自治州",
        "地区",
        "盟",
        "市",
    )

    for suffix in suffixes:
        if city.endswith(suffix):
            city = city[:-len(suffix)]
            break

    return city


def city_equal(
    actual_city: str,
    target_city: str,
) -> bool:
    """判断城市是否相同。"""

    return (
        normalize_city(actual_city)
        == normalize_city(target_city)
    )


def get_today(timezone_name: str) -> datetime_module.date:
    """按照指定时区获取今天。"""

    now = datetime_module.datetime.now(
        ZoneInfo(timezone_name)
    )

    return now.date()


def clean_temperature(value: str) -> str:
    """清洗温度。"""

    value = clean_text(value)

    value = value.replace("℃", "")
    value = value.replace("°C", "")
    value = value.replace("°", "")

    if value in ("", "-", "--", "---"):
        return "-"

    return value


def create_session() -> requests.Session:
    """创建 HTTP Session。"""

    session = requests.Session()

    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=0.5,

        status_forcelist=(
            429,
            500,
            502,
            503,
            504,
        ),

        allowed_methods=frozenset(
            {
                "GET",
                "POST",
            }
        ),

        raise_on_status=False,
    )

    adapter = HTTPAdapter(
        max_retries=retry,
        pool_connections=5,
        pool_maxsize=5,
    )

    session.mount(
        "https://",
        adapter,
    )

    session.mount(
        "http://",
        adapter,
    )

    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": (
                "text/html,application/xhtml+xml,"
                "application/json;q=0.9,*/*;q=0.8"
            ),
        }
    )

    return session


# ============================================================
# 天气获取
# ============================================================

class WeatherFetcher:
    """中国天气网天气获取器。"""

    def __init__(
        self,
        session: requests.Session,
    ):
        self.session = session

    def get_weather(
        self,
        city: str,
        target_date: datetime_module.date,
    ) -> Optional[WeatherData]:
        """获取指定城市当天的天气。"""

        city = clean_text(city)

        if not city:
            logger.error("城市名称为空")
            return None

        # 优先使用城市专属页面。
        url = WEATHER_CITY_URLS.get(
            normalize_city(city)
        )

        if url:
            urls = [url]
        else:
            logger.warning(
                "没有找到 %s 的专属页面配置",
                city,
            )
            return None

        for url in urls:
            try:
                logger.info(
                    "正在获取天气：%s",
                    url,
                )

                response = self.session.get(
                    url,
                    timeout=REQUEST_TIMEOUT,
                )

                response.raise_for_status()

                response.encoding = (
                    response.apparent_encoding
                    or "utf-8"
                )

                soup = BeautifulSoup(
                    response.text,
                    "html.parser",
                )

                result = self._parse_city_page(
                    soup=soup,
                    city=city,
                    target_date=target_date,
                )

                if result:
                    logger.info(
                        "天气获取成功："
                        "%s | %s | %s | %s",
                        result.city,
                        result.weather,
                        result.temperature,
                        result.wind,
                    )

                    return result

                logger.warning(
                    "页面中没有解析到目标天气："
                    "city=%s date=%s",
                    city,
                    target_date,
                )

            except requests.RequestException as exc:
                logger.error(
                    "天气请求失败：%s",
                    exc,
                )

            except Exception:
                logger.exception(
                    "解析天气页面发生异常"
                )

        return None

    def _parse_city_page(
        self,
        soup: BeautifulSoup,
        city: str,
        target_date: datetime_module.date,
    ) -> Optional[WeatherData]:
        """
        解析中国天气网城市页面。

        注意：
        中国天气网城市主页目前包含城市列表，
        页面中的详细天气区域可能通过 iframe 加载。

        因此：
        1. 先检查页面 HTML 中的天气表格；
        2. 再检查页面中的 iframe；
        3. 如果找到 iframe，则继续请求 iframe；
        4. 最后尝试从页面中的城市预报摘要读取数据。
        """

        # ----------------------------------------------------
        # 方案 1：当前页面 HTML 中直接寻找天气表格
        # ----------------------------------------------------

        result = self._parse_tables(
            soup=soup,
            city=city,
            target_date=target_date,
        )

        if result:
            return result

        # ----------------------------------------------------
        # 方案 2：寻找 iframe
        # ----------------------------------------------------

        iframe_urls = []

        for iframe in soup.find_all("iframe"):
            src = (
                iframe.get("src")
                or iframe.get("data-src")
                or ""
            ).strip()

            if not src:
                continue

            if src.startswith("//"):
                src = "https:" + src

            elif src.startswith("/"):
                src = (
                    "https://www.weather.com.cn"
                    + src
                )

            elif src.startswith("http://"):
                src = "https://" + src[len("http://"):]

            elif not src.startswith("http"):
                continue

            iframe_urls.append(src)

        for iframe_url in iframe_urls:
            try:
                logger.debug(
                    "请求天气 iframe：%s",
                    iframe_url,
                )

                response = self.session.get(
                    iframe_url,
                    timeout=REQUEST_TIMEOUT,
                )

                response.raise_for_status()

                response.encoding = (
                    response.apparent_encoding
                    or "utf-8"
                )

                iframe_soup = BeautifulSoup(
                    response.text,
                    "html.parser",
                )

                result = self._parse_tables(
                    soup=iframe_soup,
                    city=city,
                    target_date=target_date,
                )

                if result:
                    return result

            except requests.RequestException as exc:
                logger.debug(
                    "iframe 请求失败：%s",
                    exc,
                )

        # ----------------------------------------------------
        # 方案 3：从页面文本中的城市摘要读取
        #
        # 这个方案主要用于页面结构发生变化时，
        # 至少能够获得城市、最高温、最低温。
        # ----------------------------------------------------

        result = self._parse_summary(
            soup=soup,
            city=city,
            target_date=target_date,
        )

        return result

    def _parse_tables(
        self,
        soup: BeautifulSoup,
        city: str,
        target_date: datetime_module.date,
    ) -> Optional[WeatherData]:
        """解析天气表格。"""

        tables = soup.find_all("table")

        for table in tables:
            rows = table.find_all("tr")

            for row in rows:
                cells = row.find_all("td")

                if len(cells) < 7:
                    continue

                values = [
                    clean_text(
                        cell.get_text(
                            " ",
                            strip=True,
                        )
                    )
                    for cell in cells
                ]

                # 去除详情列
                if values and values[-1] == "详情":
                    values = values[:-1]

                if len(values) < 7:
                    continue

                # ------------------------------------------------
                # 情况 A：
                #
                # 城市
                # 白天天气
                # 白天风力
                # 最高温
                # 夜间天气
                # 夜间风力
                # 最低温
                #
                # ------------------------------------------------

                if len(values) >= 7:
                    city_index = None

                    # 城市通常在前两个字段之一。
                    for index in range(
                        min(2, len(values))
                    ):
                        if city_equal(
                            values[index],
                            city,
                        ):
                            city_index = index
                            break

                    if city_index is None:
                        continue

                    # 城市之后至少还需要 6 个字段。
                    if (
                        len(values)
                        < city_index + 7
                    ):
                        continue

                    data = values[
                        city_index:
                    ]

                    actual_city = data[0]

                    day_weather = (
                        data[1]
                        if len(data) > 1
                        else "-"
                    )

                    wind_day = (
                        data[2]
                        if len(data) > 2
                        else "-"
                    )

                    high = (
                        data[3]
                        if len(data) > 3
                        else "-"
                    )

                    night_weather = (
                        data[4]
                        if len(data) > 4
                        else "-"
                    )

                    wind_night = (
                        data[5]
                        if len(data) > 5
                        else "-"
                    )

                    low = (
                        data[6]
                        if len(data) > 6
                        else "-"
                    )

                    if day_weather in (
                        "",
                        "-",
                        "--",
                    ):
                        weather = night_weather
                    else:
                        weather = day_weather

                    if weather in (
                        "",
                        "-",
                        "--",
                    ):
                        weather = "暂无"

                    return WeatherData(
                        city=actual_city,
                        date=target_date,
                        weather=weather,
                        high_temperature=(
                            clean_temperature(high)
                        ),
                        low_temperature=(
                            clean_temperature(low)
                        ),
                        wind_day=wind_day or "-",
                        wind_night=wind_night or "-",
                    )

        return None

    def _parse_summary(
        self,
        soup: BeautifulSoup,
        city: str,
        target_date: datetime_module.date,
    ) -> Optional[WeatherData]:
        """
        从城市页面的摘要区域获取最高/最低温。

        中国天气网当前吉安页面会展示：

            吉安
            25℃/33℃

        这能作为表格解析失败时的兜底。
        """

        city_link = None

        for link in soup.find_all("a"):
            text = clean_text(
                link.get_text(
                    " ",
                    strip=True,
                )
            )

            if city_equal(text, city):
                city_link = link
                break

        if city_link is None:
            return None

        # 城市链接后面通常紧跟温度文本。
        parent = city_link.parent

        if parent:
            text = clean_text(
                parent.get_text(
                    " ",
                    strip=True,
                )
            )

            result = self._extract_temperature_pair(
                text
            )

            if result:
                low, high = result

                return WeatherData(
                    city=city,
                    date=target_date,
                    weather="暂无",
                    high_temperature=high,
                    low_temperature=low,
                    wind_day="-",
                    wind_night="-",
                )

        # 如果父节点没有温度，再检查附近文本。
        for element in (
            city_link.find_next(
                string=True
            ),
            city_link.find_next(
                "li"
            ),
            city_link.find_parent("li"),
        ):
            if not element:
                continue

            text = clean_text(
                element.get_text(
                    " ",
                    strip=True,
                )
                if hasattr(
                    element,
                    "get_text",
                )
                else str(element)
            )

            result = self._extract_temperature_pair(
                text
            )

            if result:
                low, high = result

                return WeatherData(
                    city=city,
                    date=target_date,
                    weather="暂无",
                    high_temperature=high,
                    low_temperature=low,
                    wind_day="-",
                    wind_night="-",
                )

        return None

    @staticmethod
    def _extract_temperature_pair(
        text: str,
    ) -> Optional[tuple[str, str]]:
        """
        解析：
            25℃/33℃
            25°C/33°C
        """

        match = re.search(
            r"(-?\d+(?:\.\d+)?)"
            r"\s*[℃°]?\s*/\s*"
            r"(-?\d+(?:\.\d+)?)"
            r"\s*[℃°]?",
            text,
        )

        if not match:
            return None

        low = match.group(1)
        high = match.group(2)

        return low, high


# ============================================================
# 每日寄语
# ============================================================

class InspirationService:
    """每日寄语服务。"""

    def __init__(
        self,
        session: requests.Session,
    ):
        self.session = session

    def get(self) -> str:
        """获取每日寄语。"""

        try:
            response = self.session.get(
                INSPIRATION_URL,
                timeout=INSPIRATION_TIMEOUT,
            )

            response.raise_for_status()

            data: Any = response.json()

            if not isinstance(data, dict):
                return DEFAULT_INSPIRATION

            return_obj = data.get(
                "returnObj"
            )

            if (
                isinstance(
                    return_obj,
                    list,
                )
                and return_obj
            ):
                note = return_obj[0]

                if (
                    isinstance(note, str)
                    and note.strip()
                ):
                    return clean_text(note)

        except requests.RequestException as exc:
            logger.warning(
                "每日寄语请求失败：%s",
                exc,
            )

        except ValueError as exc:
            logger.warning(
                "每日寄语 JSON 解析失败：%s",
                exc,
            )

        except Exception:
            logger.exception(
                "每日寄语解析失败"
            )

        return DEFAULT_INSPIRATION


# ============================================================
# 微信公众号
# ============================================================

class WeChatService:
    """微信公众号服务。"""

    def __init__(
        self,
        config: Config,
        session: requests.Session,
    ):
        self.config = config
        self.session = session

    def get_access_token(self) -> str:
        """获取 access_token。"""

        logger.info(
            "正在获取微信 access_token..."
        )

        response = self.session.get(
            WECHAT_TOKEN_URL,
            params={
                "grant_type": "client_credential",
                "appid": self.config.app_id,
                "secret": self.config.app_secret,
            },
            timeout=REQUEST_TIMEOUT,
        )

        response.raise_for_status()

        data = response.json()

        access_token = data.get(
            "access_token"
        )

        if access_token:
            logger.info(
                "access_token 获取成功"
            )

            return access_token

        raise RuntimeError(
            "获取微信 access_token 失败："
            f"errcode={data.get('errcode')} "
            f"errmsg={data.get('errmsg')}"
        )

    def send_weather(
        self,
        weather: WeatherData,
        note: str,
    ) -> bool:
        """发送天气模板消息。"""

        access_token = (
            self.get_access_token()
        )

        # ----------------------------------------------------
        # 模板字段
        # ----------------------------------------------------

        message_data: Dict[str, Any] = {
            self.config.date_field: {
                "value": weather.date.strftime(
                    "%Y年%m月%d日"
                ),
                "color": "#173177",
            },

            self.config.region_field: {
                "value": weather.city,
                "color": "#173177",
            },

            self.config.weather_field: {
                "value": weather.weather,
                "color": "#173177",
            },

            self.config.temp_field: {
                "value": weather.temperature,
                "color": "#FF0000",
            },

            self.config.wind_field: {
                "value": weather.wind,
                "color": "#173177",
            },

            self.config.note_field: {
                "value": note,
                "color": "#FF00FF",
            },
        }

        payload = {
            "touser": self.config.open_id,

            "template_id": (
                self.config.template_id
            ),

            "url": (
                "https://www.weather.com.cn/"
            ),

            "data": message_data,
        }

        logger.info(
            "正在发送微信天气消息..."
        )

        response = self.session.post(
            WECHAT_TEMPLATE_SEND_URL,
            params={
                "access_token": access_token
            },
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )

        response.raise_for_status()

        result = response.json()

        errcode = result.get(
            "errcode"
        )

        if errcode == 0:
            logger.info(
                "微信天气消息发送成功"
            )
            return True

        # 不打印 AppSecret。
        logger.error(
            "微信消息发送失败："
            "errcode=%s, errmsg=%s",
            errcode,
            result.get("errmsg"),
        )

        raise RuntimeError(
            "微信消息发送失败："
            f"errcode={errcode}, "
            f"errmsg={result.get('errmsg')}"
        )


# ============================================================
# 主程序
# ============================================================

def run(
    config: Config,
    city: str,
) -> bool:
    """运行完整推送流程。"""

    target_date = get_today(
        config.timezone
    )

    logger.info(
        "========================================"
    )

    logger.info(
        "%s 开始",
        APP_NAME,
    )

    logger.info(
        "城市：%s",
        city,
    )

    logger.info(
        "日期：%s",
        target_date.strftime(
            "%Y-%m-%d"
        ),
    )

    logger.info(
        "时区：%s",
        config.timezone,
    )

    logger.info(
        "========================================"
    )

    session = create_session()

    try:
        # ----------------------------------------------------
        # 1. 天气
        # ----------------------------------------------------

        weather = WeatherFetcher(
            session
        ).get_weather(
            city=city,
            target_date=target_date,
        )

        if weather is None:
            raise RuntimeError(
                f"没有获取到 {city} 的天气数据"
            )

        logger.info(
            "天气：%s",
            weather.weather,
        )

        logger.info(
            "温度：%s",
            weather.temperature,
        )

        logger.info(
            "风力：%s",
            weather.wind,
        )

        # ----------------------------------------------------
        # 2. 每日寄语
        # ----------------------------------------------------

        note = InspirationService(
            session
        ).get()

        logger.info(
            "每日寄语：%s",
            note,
        )

        # ----------------------------------------------------
        # 3. 微信推送
        # ----------------------------------------------------

        WeChatService(
            config=config,
            session=session,
        ).send_weather(
            weather=weather,
            note=note,
        )

        logger.info(
            "========================================"
        )

        logger.info(
            "天气推送全部完成"
        )

        logger.info(
            "========================================"
        )

        return True

    finally:
        session.close()


# ============================================================
# 命令行
# ============================================================

def main() -> int:
    """程序入口。"""

    parser = argparse.ArgumentParser(
        description="微信公众号天气推送"
    )

    parser.add_argument(
        "--city",
        default=None,
        help="城市名称，例如：吉安",
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="开启 DEBUG 日志",
    )

    args = parser.parse_args()

    if args.debug:
        logger.setLevel(
            logging.DEBUG
        )

    # --------------------------------------------------------
    # 读取配置
    # --------------------------------------------------------

    config = Config.from_environment()

    try:
        config.validate()

    except ValueError as exc:
        logger.error(
            "%s",
            exc,
        )
        return 1

    city = (
        args.city
        or config.city
    ).strip()

    if not city:
        logger.error(
            "城市不能为空"
        )
        return 1

    # --------------------------------------------------------
    # 执行
    # --------------------------------------------------------

    try:
        success = run(
            config=config,
            city=city,
        )

        return 0 if success else 1

    except requests.RequestException as exc:
        logger.error(
            "网络请求失败：%s",
            exc,
        )

        return 1

    except Exception as exc:
        logger.error(
            "程序运行失败：%s",
            exc,
        )

        logger.debug(
            "完整异常：",
            exc_info=True,
        )

        return 1


if __name__ == "__main__":
    sys.exit(main())
```
