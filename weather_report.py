```python
"""
微信天气推送服务
================

功能：
1. 从中国天气网获取指定城市当天的天气预报
2. 获取微信公众号 access_token
3. 获取每日寄语
4. 通过微信公众号模板消息发送天气信息

运行：
    python weather_push.py
    python weather_push.py --city 吉安

环境变量：
    APP_ID          微信公众号 AppID
    APP_SECRET      微信公众号 AppSecret
    OPEN_ID         接收消息的用户 OpenID
    TEMPLATE_ID     微信模板 ID

可选环境变量：
    CITY            默认城市，默认：吉安
    REQUEST_TIMEOUT 请求超时时间，默认：10
    NOTE_TIMEOUT    每日寄语请求超时时间，默认：5
    TZ              时区，默认：Asia/Shanghai
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import re
import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ============================================================
# 日志配置
# ============================================================

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("weather_push")


# ============================================================
# 常量
# ============================================================

WEATHER_URLS = [
    "https://www.weather.com.cn/textFC/hb.shtml",  # 华北
    "https://www.weather.com.cn/textFC/db.shtml",  # 东北
    "https://www.weather.com.cn/textFC/hd.shtml",  # 华东
    "https://www.weather.com.cn/textFC/hz.shtml",  # 华中
    "https://www.weather.com.cn/textFC/hn.shtml",  # 华南
    "https://www.weather.com.cn/textFC/xb.shtml",  # 西北
    "https://www.weather.com.cn/textFC/xn.shtml",  # 西南
]

WECHAT_TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/token"

WECHAT_TEMPLATE_SEND_URL = (
    "https://api.weixin.qq.com/cgi-bin/message/template/send"
)

INSPIRATION_URL = (
    "https://api.lovelive.tools/api/SweetNothings/Serialization/Json"
)

DEFAULT_WEATHER_URL = "https://www.weather.com.cn/"

DEFAULT_CITY = "吉安"
DEFAULT_TIMEZONE = "Asia/Shanghai"

DEFAULT_REQUEST_TIMEOUT = 10
DEFAULT_NOTE_TIMEOUT = 5

DEFAULT_NOTE = "愿你的一天充满阳光和微笑！"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)


# ============================================================
# 配置
# ============================================================

@dataclass(frozen=True)
class Config:
    """应用配置。"""

    app_id: str
    app_secret: str
    open_id: str
    template_id: str

    city: str = DEFAULT_CITY
    timezone: str = DEFAULT_TIMEZONE

    request_timeout: int = DEFAULT_REQUEST_TIMEOUT
    note_timeout: int = DEFAULT_NOTE_TIMEOUT

    @classmethod
    def from_env(cls) -> "Config":
        """从环境变量读取配置。"""

        return cls(
            app_id=os.getenv("APP_ID", "").strip(),
            app_secret=os.getenv("APP_SECRET", "").strip(),
            open_id=os.getenv("OPEN_ID", "").strip(),
            template_id=os.getenv("TEMPLATE_ID", "").strip(),
            city=os.getenv("CITY", DEFAULT_CITY).strip() or DEFAULT_CITY,
            timezone=os.getenv("TZ", DEFAULT_TIMEZONE).strip()
            or DEFAULT_TIMEZONE,
            request_timeout=_read_positive_int(
                "REQUEST_TIMEOUT",
                DEFAULT_REQUEST_TIMEOUT,
            ),
            note_timeout=_read_positive_int(
                "NOTE_TIMEOUT",
                DEFAULT_NOTE_TIMEOUT,
            ),
        )

    def validate(self) -> None:
        """检查必要配置。"""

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
            raise RuntimeError(
                "缺少必要的环境变量："
                + ", ".join(missing)
            )

        try:
            ZoneInfo(self.timezone)
        except Exception as exc:
            raise RuntimeError(
                f"无效时区配置：{self.timezone}"
            ) from exc


def _read_positive_int(name: str, default: int) -> int:
    """读取正整数环境变量。"""

    value = os.getenv(name)

    if not value:
        return default

    try:
        result = int(value)

        if result <= 0:
            raise ValueError

        return result

    except ValueError:
        logger.warning(
            "%s=%r 不是有效正整数，使用默认值 %s",
            name,
            value,
            default,
        )
        return default


# ============================================================
# HTTP Session
# ============================================================

def create_session() -> requests.Session:
    """创建带连接池和重试机制的 HTTP Session。"""

    session = requests.Session()

    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
        raise_on_status=False,
    )

    adapter = HTTPAdapter(
        max_retries=retry,
        pool_connections=10,
        pool_maxsize=10,
    )

    session.mount("http://", adapter)
    session.mount("https://", adapter)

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
# 数据模型
# ============================================================

@dataclass(frozen=True)
class WeatherData:
    """天气数据。"""

    city: str
    temperature: str
    weather: str
    wind: str
    date: dt.date

    def as_tuple(self) -> Tuple[str, str, str, str]:
        """兼容原来的元组结构。"""

        return (
            self.city,
            self.temperature,
            self.weather,
            self.wind,
        )


# ============================================================
# 工具函数
# ============================================================

def get_today(timezone_name: str) -> dt.date:
    """按照指定时区获取今天的日期。"""

    timezone = ZoneInfo(timezone_name)

    return dt.datetime.now(timezone).date()


def normalize_city_name(city: str) -> str:
    """
    标准化城市名称。

    例如：
        吉安   -> 吉安
        吉安市 -> 吉安
        北京市 -> 北京
    """

    city = re.sub(r"\s+", "", city.strip())

    suffixes = (
        "特别行政区",
        "自治州",
        "地区",
        "盟",
        "市",
    )

    for suffix in suffixes:
        if city.endswith(suffix):
            city = city[: -len(suffix)]
            break

    return city


def clean_text(value: str) -> str:
    """清洗 HTML 文本。"""

    value = value.replace("\xa0", " ")
    value = value.replace("\u3000", " ")

    return re.sub(r"\s+", " ", value).strip()


def is_missing(value: str) -> bool:
    """判断天气字段是否为空。"""

    value = clean_text(value)

    return value in {
        "",
        "-",
        "--",
        "---",
        "暂无",
        "无",
    }


# ============================================================
# 天气抓取
# ============================================================

class WeatherFetcher:
    """中国天气网天气获取器。"""

    def __init__(
        self,
        session: requests.Session,
        timeout: int = DEFAULT_REQUEST_TIMEOUT,
    ) -> None:
        self.session = session
        self.timeout = timeout

    def fetch_weather_data(
        self,
        city: str,
        target_date: Optional[dt.date] = None,
    ) -> Optional[WeatherData]:
        """
        获取指定城市指定日期的天气。

        如果 target_date 未提供，则使用当天日期。
        """

        city = city.strip()

        if not city:
            logger.error("城市名称不能为空")
            return None

        if target_date is None:
            target_date = dt.date.today()

        normalized_target = normalize_city_name(city)

        logger.info(
            "开始获取天气：城市=%s，目标日期=%s",
            city,
            target_date.isoformat(),
        )

        for url in WEATHER_URLS:
            try:
                logger.debug("请求天气页面：%s", url)

                response = self.session.get(
                    url,
                    timeout=self.timeout,
                )

                response.raise_for_status()

                # 中国天气网当前页面是 UTF-8。
                response.encoding = response.apparent_encoding or "utf-8"

                soup = BeautifulSoup(
                    response.text,
                    "html.parser",
                )

                result = self._search_city(
                    soup=soup,
                    target_city=normalized_target,
                    target_date=target_date,
                )

                if result:
                    logger.info(
                        "成功获取天气：%s",
                        result,
                    )
                    return result

            except requests.RequestException as exc:
                logger.warning(
                    "请求天气页面失败：%s | %s",
                    url,
                    exc,
                )

            except Exception:
                logger.exception(
                    "解析天气页面时发生异常：%s",
                    url,
                )

        logger.error(
            "所有天气页面都没有找到城市：%s，日期：%s",
            city,
            target_date,
        )

        return None

    def _search_city(
        self,
        soup: BeautifulSoup,
        target_city: str,
        target_date: dt.date,
    ) -> Optional[WeatherData]:
        """
        在页面中查找目标日期对应的城市。

        中国天气网页面按日期组织多组 table。
        不再简单使用 table.find_all("tr")[2:]。
        """

        tables = soup.find_all("table")

        if not tables:
            logger.warning("页面中没有找到 table")
            return None

        # 当前页面通常以“周X(月日)”作为日期标题。
        target_date_text = (
            f"({target_date.month}月{target_date.day}日)"
        )

        for table in tables:
            rows = table.find_all("tr")

            if len(rows) < 2:
                continue

            header_text = clean_text(
                table.get_text(" ", strip=True)
            )

            # 判断这个 table 是否属于目标日期。
            #
            # 页面日期可能出现在表头附近，例如：
            # 周日(8月30日)白天
            # 周日(8月30日)夜间
            if target_date_text not in header_text:
                continue

            result = self._search_city_in_table(
                table=table,
                target_city=target_city,
                target_date=target_date,
            )

            if result:
                return result

        # 如果页面结构变化导致无法识别日期，
        # 再使用第二套兼容解析方式。
        logger.warning(
            "没有通过日期表头找到数据，尝试兼容解析：%s",
            target_city,
        )

        return self._fallback_search(
            soup=soup,
            target_city=target_city,
            target_date=target_date,
        )

    def _search_city_in_table(
        self,
        table,
        target_city: str,
        target_date: dt.date,
    ) -> Optional[WeatherData]:
        """在一个日期对应的表格中搜索城市。"""

        rows = table.find_all("tr")

        for row in rows:
            cells = row.find_all("td")

            # 当前中国天气网文字版表格：
            #
            # 省/城市
            # 城市
            # 白天天气
            # 白天风力
            # 最高气温
            # 夜间天气
            # 夜间风力
            # 最低气温
            #
            # 最后还可能存在“详情”单元格。
            if len(cells) < 8:
                continue

            values = [
                clean_text(cell.get_text(" ", strip=True))
                for cell in cells
            ]

            # 去掉最后的“详情”字段。
            if values and values[-1] == "详情":
                values = values[:-1]

            if len(values) < 7:
                continue

            # 正常情况下：
            # [省, 城市, 白天天气, 白天风力,
            #  最高温, 夜间天气, 夜间风力, 最低温]
            city_candidates = values[:2]

            if not any(
                self._city_matches(
                    candidate,
                    target_city,
                )
                for candidate in city_candidates
            ):
                continue

            return self._build_weather_data(
                values=values,
                target_date=target_date,
            )

        return None

    @staticmethod
    def _city_matches(
        actual: str,
        target: str,
    ) -> bool:
        """判断城市名称是否匹配。"""

        actual_normalized = normalize_city_name(actual)
        target_normalized = normalize_city_name(target)

        return (
            actual_normalized == target_normalized
            or actual_normalized.endswith(target_normalized)
            or target_normalized.endswith(actual_normalized)
        )

    def _build_weather_data(
        self,
        values,
        target_date: dt.date,
    ) -> WeatherData:
        """根据天气表格字段构建 WeatherData。"""

        # 通常情况下 values 为：
        #
        # 0 省
        # 1 城市
        # 2 白天天气
        # 3 白天风力
        # 4 最高温
        # 5 夜间天气
        # 6 夜间风力
        # 7 最低温

        city_name = values[1]

        day_weather = values[2] if len(values) > 2 else "-"
        day_wind = values[3] if len(values) > 3 else "-"
        high_temp = values[4] if len(values) > 4 else "-"

        night_weather = values[5] if len(values) > 5 else "-"
        night_wind = values[6] if len(values) > 6 else "-"
        low_temp = values[7] if len(values) > 7 else "-"

        # 天气：
        # 优先白天，白天无数据则使用夜间。
        if not is_missing(day_weather):
            weather = day_weather
        elif not is_missing(night_weather):
            weather = night_weather
        else:
            weather = "天气数据缺失"

        # 温度。
        high_temp = self._clean_temperature(high_temp)
        low_temp = self._clean_temperature(low_temp)

        if (
            not is_missing(high_temp)
            and not is_missing(low_temp)
        ):
            temperature = f"{low_temp}~{high_temp}℃"

        elif not is_missing(low_temp):
            temperature = f"{low_temp}℃"

        elif not is_missing(high_temp):
            temperature = f"{high_temp}℃"

        else:
            temperature = "温度数据缺失"

        # 风力。
        if not is_missing(day_wind):
            wind = day_wind
        elif not is_missing(night_wind):
            wind = night_wind
        else:
            wind = "风力数据缺失"

        return WeatherData(
            city=city_name,
            temperature=temperature,
            weather=weather,
            wind=wind,
            date=target_date,
        )

    @staticmethod
    def _clean_temperature(value: str) -> str:
        """清洗温度数据。"""

        value = clean_text(value)

        value = value.replace("℃", "")
        value = value.replace("°C", "")
        value = value.replace("°", "")

        return value

    def _fallback_search(
        self,
        soup: BeautifulSoup,
        target_city: str,
        target_date: dt.date,
    ) -> Optional[WeatherData]:
        """
        兼容解析。

        如果页面结构变化导致无法识别日期，
        尝试从所有表格中寻找城市。

        注意：
        这只是兜底方案，优先使用日期匹配。
        """

        tables = soup.find_all("table")

        for table in tables:
            rows = table.find_all("tr")

            for row in rows:
                cells = row.find_all("td")

                if len(cells) < 8:
                    continue

                values = [
                    clean_text(cell.get_text(" ", strip=True))
                    for cell in cells
                ]

                if values and values[-1] == "详情":
                    values = values[:-1]

                if len(values) < 7:
                    continue

                if not any(
                    self._city_matches(
                        candidate,
                        target_city,
                    )
                    for candidate in values[:2]
                ):
                    continue

                logger.warning(
                    "使用兼容解析获取 %s，"
                    "请注意日期结构可能发生变化。",
                    target_city,
                )

                return self._build_weather_data(
                    values=values,
                    target_date=target_date,
                )

        return None


# ============================================================
# 微信 API
# ============================================================

class WeChatAPI:
    """微信公众号 API 封装。"""

    _token_cache: Optional[str] = None
    _token_expires_at: Optional[dt.datetime] = None
    _token_lock = threading.Lock()

    def __init__(
        self,
        config: Config,
        session: requests.Session,
    ) -> None:
        self.config = config
        self.session = session

    def get_access_token(self) -> Optional[str]:
        """
        获取 access_token。

        自动缓存 access_token，避免每次运行都重复请求。
        """

        now = dt.datetime.now(dt.timezone.utc)

        with self._token_lock:
            if (
                self._token_cache
                and self._token_expires_at
                and now < self._token_expires_at
            ):
                logger.debug("使用缓存中的 access_token")
                return self._token_cache

            logger.info("正在获取新的微信 access_token...")

            params = {
                "grant_type": "client_credential",
                "appid": self.config.app_id,
                "secret": self.config.app_secret,
            }

            try:
                response = self.session.get(
                    WECHAT_TOKEN_URL,
                    params=params,
                    timeout=self.config.request_timeout,
                )

                response.raise_for_status()

                data = response.json()

            except requests.RequestException as exc:
                logger.error(
                    "请求微信 access_token 接口失败：%s",
                    exc,
                )
                return None

            except ValueError as exc:
                logger.error(
                    "微信 access_token 返回的不是有效 JSON：%s",
                    exc,
                )
                return None

            access_token = data.get("access_token")

            if not access_token:
                logger.error(
                    "获取 access_token 失败：errcode=%s, errmsg=%s",
                    data.get("errcode"),
                    data.get("errmsg"),
                )
                return None

            expires_in = int(data.get("expires_in", 7200))

            # 提前 5 分钟过期，避免临界时间请求失败。
            cache_seconds = max(expires_in - 300, 60)

            self._token_cache = access_token
            self._token_expires_at = (
                now + dt.timedelta(seconds=cache_seconds)
            )

            logger.info("access_token 获取成功")

            return access_token

    def send_weather_message(
        self,
        access_token: str,
        weather_data: WeatherData,
        daily_note: str,
    ) -> bool:
        """发送天气模板消息。"""

        if not access_token:
            logger.error("access_token 为空")
            return False

        message_data = self._build_message_data(
            weather_data=weather_data,
            daily_note=daily_note,
        )

        params = {
            "access_token": access_token,
        }

        try:
            response = self.session.post(
                WECHAT_TEMPLATE_SEND_URL,
                params=params,
                json=message_data,
                timeout=self.config.request_timeout,
            )

            response.raise_for_status()

            result = response.json()

        except requests.RequestException as exc:
            logger.error(
                "发送微信模板消息请求失败：%s",
                exc,
            )
            return False

        except ValueError as exc:
            logger.error(
                "微信发送接口返回的不是有效 JSON：%s",
                exc,
            )
            return False

        errcode = result.get("errcode")

        if errcode == 0:
            logger.info("微信天气消息发送成功")
            return True

        logger.error(
            "微信天气消息发送失败：errcode=%s, errmsg=%s, result=%s",
            errcode,
            result.get("errmsg"),
            result,
        )

        # access_token 失效。
        # 清除缓存，下次重新获取。
        if errcode in {40001, 40014, 42001}:
            logger.warning(
                "检测到 access_token 可能失效，清除 Token 缓存"
            )

            self.clear_token_cache()

        return False

    def _build_message_data(
        self,
        weather_data: WeatherData,
        daily_note: str,
    ) -> Dict[str, Any]:
        """构建微信模板消息 JSON。"""

        today_str = weather_data.date.strftime(
            "%Y年%m月%d日"
        )

        return {
            "touser": self.config.open_id,
            "template_id": self.config.template_id,

            # 用户点击模板消息后的跳转地址。
            "url": DEFAULT_WEATHER_URL,

            "data": {
                "date": {
                    "value": today_str,
                    "color": "#173177",
                },
                "region": {
                    "value": weather_data.city,
                    "color": "#173177",
                },
                "weather": {
                    "value": weather_data.weather,
                    "color": "#173177",
                },
                "temp": {
                    "value": weather_data.temperature,
                    "color": "#FF0000",
                },
                "wind_dir": {
                    "value": weather_data.wind,
                    "color": "#173177",
                },
                "today_note": {
                    "value": daily_note,
                    "color": "#FF00FF",
                },
            },
        }

    @classmethod
    def clear_token_cache(cls) -> None:
        """清除 Token 缓存。"""

        with cls._token_lock:
            cls._token_cache = None
            cls._token_expires_at = None


# ============================================================
# 每日寄语
# ============================================================

class DailyInspiration:
    """每日寄语获取器。"""

    def __init__(
        self,
        session: requests.Session,
        timeout: int = DEFAULT_NOTE_TIMEOUT,
    ) -> None:
        self.session = session
        self.timeout = timeout

    def get_daily_inspiration(self) -> str:
        """获取每日寄语，失败时使用备用内容。"""

        try:
            response = self.session.get(
                INSPIRATION_URL,
                timeout=self.timeout,
            )

            response.raise_for_status()

            data = response.json()

        except requests.RequestException as exc:
            logger.warning(
                "获取每日寄语请求失败：%s",
                exc,
            )
            return DEFAULT_NOTE

        except ValueError as exc:
            logger.warning(
                "每日寄语接口返回无效 JSON：%s",
                exc,
            )
            return DEFAULT_NOTE

        try:
            return self._extract_note(data)

        except (KeyError, IndexError, TypeError, AttributeError):
            logger.warning(
                "每日寄语接口数据结构异常：%s",
                data,
            )
            return DEFAULT_NOTE

    @staticmethod
    def _extract_note(data: Any) -> str:
        """从 API 返回值中提取寄语。"""

        if not isinstance(data, dict):
            return DEFAULT_NOTE

        return_obj = data.get("returnObj")

        if isinstance(return_obj, list) and return_obj:
            note = return_obj[0]

            if isinstance(note, str) and note.strip():
                return clean_text(note)

        return DEFAULT_NOTE


# ============================================================
# 主控制器
# ============================================================

class WeatherReporter:
    """天气推送主控制器。"""

    def __init__(self, config: Config) -> None:
        self.config = config

        self.session = create_session()

        self.weather_fetcher = WeatherFetcher(
            session=self.session,
            timeout=config.request_timeout,
        )

        self.wechat_api = WeChatAPI(
            config=config,
            session=self.session,
        )

        self.daily_inspiration = DailyInspiration(
            session=self.session,
            timeout=config.note_timeout,
        )

    def report_weather(self, city: str) -> bool:
        """执行完整天气推送流程。"""

        city = city.strip()

        if not city:
            logger.error("城市不能为空")
            return False

        target_date = get_today(self.config.timezone)

        logger.info("=" * 60)
        logger.info("开始天气推送")
        logger.info("城市：%s", city)
        logger.info("日期：%s", target_date)
        logger.info("时区：%s", self.config.timezone)
        logger.info("=" * 60)

        # ----------------------------------------------------
        # 1. 获取天气
        # ----------------------------------------------------

        weather_data = self.weather_fetcher.fetch_weather_data(
            city=city,
            target_date=target_date,
        )

        if weather_data is None:
            logger.error("天气数据获取失败")
            return False

        logger.info(
            "天气：城市=%s，日期=%s，天气=%s，温度=%s，风力=%s",
            weather_data.city,
            weather_data.date,
            weather_data.weather,
            weather_data.temperature,
            weather_data.wind,
        )

        # ----------------------------------------------------
        # 2. 获取微信 Token
        # ----------------------------------------------------

        access_token = self.wechat_api.get_access_token()

        if not access_token:
            logger.error("获取微信 access_token 失败")
            return False

        # ----------------------------------------------------
        # 3. 获取每日寄语
        # ----------------------------------------------------

        daily_note = (
            self.daily_inspiration.get_daily_inspiration()
        )

        logger.info("每日寄语：%s", daily_note)

        # ----------------------------------------------------
        # 4. 发送微信
        # ----------------------------------------------------

        success = self.wechat_api.send_weather_message(
            access_token=access_token,
            weather_data=weather_data,
            daily_note=daily_note,
        )

        if success:
            logger.info("=" * 60)
            logger.info("天气推送完成")
            logger.info("=" * 60)
        else:
            logger.error("=" * 60)
            logger.error("天气推送失败")
            logger.error("=" * 60)

        return success

    def close(self) -> None:
        """关闭 HTTP Session。"""

        self.session.close()


# ============================================================
# 命令行
# ============================================================

def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""

    parser = argparse.ArgumentParser(
        description="微信公众号天气推送服务"
    )

    parser.add_argument(
        "--city",
        default=None,
        help="城市名称，例如：吉安、北京、上海",
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="开启 DEBUG 日志",
    )

    return parser.parse_args()


# ============================================================
# main
# ============================================================

def main() -> int:
    """程序入口。"""

    args = parse_args()

    if args.debug:
        logger.setLevel(logging.DEBUG)

    try:
        config = Config.from_env()

        config.validate()

    except RuntimeError as exc:
        logger.error("%s", exc)
        return 1

    city = args.city or config.city

    reporter = WeatherReporter(config)

    try:
        success = reporter.report_weather(city)

        return 0 if success else 1

    except KeyboardInterrupt:
        logger.warning("程序被用户中断")
        return 130

    except Exception:
        logger.exception("程序发生未处理异常")
        return 1

    finally:
        reporter.close()


if __name__ == "__main__":
    raise SystemExit(main())
```
