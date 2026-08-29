```python
"""
微信天气推送服务
功能：从天气网站抓取数据，通过微信模板消息推送给指定用户
运行环境：GitHub Actions
"""

import os
import datetime
from zoneinfo import ZoneInfo
from typing import Optional, Tuple, Dict, Any

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ============================================================
# 配置
# ============================================================

# 中国天气网天气页面
WEATHER_URLS = [
    "https://www.weather.com.cn/textFC/hb.shtml",   # 华北
    "https://www.weather.com.cn/textFC/db.shtml",   # 东北
    "https://www.weather.com.cn/textFC/hd.shtml",   # 华东
    "https://www.weather.com.cn/textFC/hz.shtml",   # 华中
    "https://www.weather.com.cn/textFC/hn.shtml",   # 华南
    "https://www.weather.com.cn/textFC/xb.shtml",   # 西北
    "https://www.weather.com.cn/textFC/xn.shtml",   # 西南
]


# 默认城市
CITY = os.environ.get("CITY", "吉安").strip()


# 微信公众号配置
APP_ID = os.environ.get("APP_ID", "").strip()
APP_SECRET = os.environ.get("APP_SECRET", "").strip()
OPEN_ID = os.environ.get("OPEN_ID", "").strip()
WEATHER_TEMPLATE_ID = os.environ.get("TEMPLATE_ID", "").strip()


# 中国时区
TIMEZONE = "Asia/Shanghai"


# 请求超时时间
REQUEST_TIMEOUT = 15


# ============================================================
# 日志
# ============================================================

def log(message: str) -> None:
    """统一输出日志"""
    now = datetime.datetime.now(
        ZoneInfo(TIMEZONE)
    ).strftime("%Y-%m-%d %H:%M:%S")

    print(f"[{now}] {message}")


# ============================================================
# HTTP Session
# ============================================================

def create_session() -> requests.Session:
    """创建带自动重试功能的 HTTP Session"""

    session = requests.Session()

    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=1,
        status_forcelist=[
            429,
            500,
            502,
            503,
            504,
        ],
        allowed_methods=[
            "GET",
            "POST",
        ],
    )

    adapter = HTTPAdapter(
        max_retries=retry
    )

    session.mount(
        "http://",
        adapter
    )

    session.mount(
        "https://",
        adapter
    )

    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 "
            "(Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 "
            "(KHTML, like Gecko) "
            "Chrome/131.0 Safari/537.36"
        )
    })

    return session


# ============================================================
# 天气数据获取
# ============================================================

class WeatherFetcher:
    """天气数据获取器"""

    def __init__(self, session: requests.Session):
        self.session = session

    def fetch_weather_data(
        self,
        city: str
    ) -> Optional[Tuple[str, str, str, str]]:
        """
        获取指定城市的天气信息

        Args:
            city: 城市名称

        Returns:
            元组：
            (城市名, 温度范围, 天气类型, 风向风力)

            如果未找到则返回 None
        """

        log(f"开始获取 {city} 的天气信息...")

        for url in WEATHER_URLS:

            try:
                log(f"正在访问天气网站：{url}")

                response = self.session.get(
                    url,
                    timeout=REQUEST_TIMEOUT
                )

                response.raise_for_status()

                # 中国天气网部分页面可能使用 GBK
                if response.apparent_encoding:
                    response.encoding = (
                        response.apparent_encoding
                    )
                else:
                    response.encoding = "utf-8"

                soup = BeautifulSoup(
                    response.text,
                    "html.parser"
                )

                div_con_midtab = soup.find(
                    "div",
                    class_="conMidtab"
                )

                if not div_con_midtab:
                    log(
                        f"页面没有找到 conMidtab：{url}"
                    )
                    continue

                result = self._search_city_in_tables(
                    div_con_midtab,
                    city
                )

                if result:
                    log(
                        f"天气获取成功：{result}"
                    )

                    return result

            except requests.RequestException as e:
                log(
                    f"请求天气数据失败 {url}: {e}"
                )

            except Exception as e:
                log(
                    f"解析天气数据失败 {url}: {e}"
                )

        log(
            f"未找到城市 '{city}' 的天气信息"
        )

        return None

    def _search_city_in_tables(
        self,
        div_con_midtab,
        target_city: str
    ) -> Optional[Tuple[str, str, str, str]]:
        """在表格中搜索指定城市"""

        tables = div_con_midtab.find_all(
            "table"
        )

        for table in tables:

            rows = table.find_all("tr")

            # 保留你原来的跳过表头逻辑
            rows = rows[2:]

            for row in rows:

                cells = row.find_all("td")

                if len(cells) < 8:
                    continue

                city_cell = cells[-8]

                city_name = city_cell.get_text(
                    strip=True
                )

                if city_name == target_city:

                    return self._extract_weather_data(
                        cells,
                        city_name
                    )

        return None

    @staticmethod
    def _extract_weather_data(
        cells,
        city_name: str
    ) -> Tuple[str, str, str, str]:
        """从表格单元格中提取天气数据"""

        high_temp = cells[-5].get_text(
            strip=True
        )

        low_temp = cells[-2].get_text(
            strip=True
        )

        weather_day = cells[-7].get_text(
            strip=True
        )

        weather_night = cells[-4].get_text(
            strip=True
        )

        wind_day = cells[-6].get_text(
            strip=True
        )

        wind_night = cells[-3].get_text(
            strip=True
        )

        # ----------------------------------------------------
        # 温度
        # ----------------------------------------------------

        if (
            high_temp != "-"
            and low_temp != "-"
        ):
            temperature = (
                f"{low_temp}~{high_temp}°C"
            )

        elif low_temp != "-":
            temperature = (
                f"{low_temp}°C"
            )

        elif high_temp != "-":
            temperature = (
                f"{high_temp}°C"
            )

        else:
            temperature = "温度数据缺失"

        # ----------------------------------------------------
        # 天气
        # ----------------------------------------------------

        weather_type = weather_day

        if weather_type in (
            "",
            "-",
            "--"
        ):
            weather_type = weather_night

        if weather_type in (
            "",
            "-",
            "--"
        ):
            weather_type = "天气数据缺失"

        # ----------------------------------------------------
        # 风向风力
        # ----------------------------------------------------

        if wind_day and wind_day not in (
            "-",
            "--"
        ):
            wind = wind_day

        elif wind_night and wind_night not in (
            "-",
            "--"
        ):
            wind = wind_night

        else:
            wind = "风力数据缺失"

        return (
            city_name,
            temperature,
            weather_type,
            wind
        )


# ============================================================
# 微信 API
# ============================================================

class WeChatAPI:
    """微信 API 接口封装"""

    def __init__(self, session: requests.Session):
        self.session = session

    def get_access_token(
        self
    ) -> Optional[str]:
        """
        获取微信公众号 access_token

        Returns:
            access_token
        """

        if not APP_ID or not APP_SECRET:
            log(
                "错误：APP_ID 或 APP_SECRET 未配置"
            )

            return None

        url = (
            "https://api.weixin.qq.com/"
            "cgi-bin/token"
        )

        params = {
            "grant_type": "client_credential",
            "appid": APP_ID,
            "secret": APP_SECRET
        }

        try:

            log(
                "正在获取微信 access_token..."
            )

            response = self.session.get(
                url,
                params=params,
                timeout=REQUEST_TIMEOUT
            )

            response.raise_for_status()

            data = response.json()

            access_token = data.get(
                "access_token"
            )

            if access_token:

                log(
                    "微信 access_token 获取成功"
                )

                return access_token

            log(
                "获取 access_token 失败："
                f"errcode={data.get('errcode')}, "
                f"errmsg={data.get('errmsg')}"
            )

            return None

        except requests.RequestException as e:

            log(
                f"请求 access_token 失败：{e}"
            )

            return None

        except ValueError as e:

            log(
                f"微信接口返回 JSON 解析失败：{e}"
            )

            return None

    def send_weather_message(
        self,
        access_token: str,
        weather_data: Tuple[str, str, str, str],
        daily_note: str
    ) -> bool:
        """
        发送微信模板消息

        Args:
            access_token: 微信访问令牌
            weather_data:
                (城市, 温度, 天气, 风力)
            daily_note:
                每日寄语

        Returns:
            是否发送成功
        """

        if not access_token:
            log(
                "错误：access_token 为空"
            )
            return False

        if not OPEN_ID:
            log(
                "错误：OPEN_ID 未配置"
            )
            return False

        if not WEATHER_TEMPLATE_ID:
            log(
                "错误：TEMPLATE_ID 未配置"
            )
            return False

        message_data = (
            self._build_message_data(
                weather_data,
                daily_note
            )
        )

        url = (
            "https://api.weixin.qq.com/"
            "cgi-bin/message/template/send"
        )

        params = {
            "access_token": access_token
        }

        try:

            log(
                "正在发送微信天气消息..."
            )

            response = self.session.post(
                url,
                params=params,
                json=message_data,
                timeout=REQUEST_TIMEOUT
            )

            response.raise_for_status()

            result = response.json()

            if result.get("errcode") == 0:

                log(
                    "微信天气消息发送成功！"
                )

                return True

            log(
                "微信消息发送失败："
                f"errcode={result.get('errcode')}, "
                f"errmsg={result.get('errmsg')}"
            )

            return False

        except requests.RequestException as e:

            log(
                f"发送微信消息失败：{e}"
            )

            return False

        except ValueError as e:

            log(
                f"微信发送接口 JSON 解析失败：{e}"
            )

            return False

    @staticmethod
    def _build_message_data(
        weather_data: Tuple[str, str, str, str],
        daily_note: str
    ) -> Dict[str, Any]:
        """构建微信模板消息数据"""

        # 使用北京时间，而不是 GitHub Runner 的 UTC 时间
        today = datetime.datetime.now(
            ZoneInfo(TIMEZONE)
        ).date()

        today_str = today.strftime(
            "%Y年%m月%d日"
        )

        return {
            "touser": OPEN_ID,

            "template_id": WEATHER_TEMPLATE_ID,

            "url": (
                "https://www.weather.com.cn/"
            ),

            "data": {

                "date": {
                    "value": today_str,
                    "color": "#173177"
                },

                "region": {
                    "value": weather_data[0],
                    "color": "#173177"
                },

                "weather": {
                    "value": weather_data[2],
                    "color": "#173177"
                },

                "temp": {
                    "value": weather_data[1],
                    "color": "#FF0000"
                },

                "wind_dir": {
                    "value": weather_data[3],
                    "color": "#173177"
                },

                "today_note": {
                    "value": daily_note,
                    "color": "#FF00FF"
                }
            }
        }


# ============================================================
# 每日寄语
# ============================================================

class DailyInspiration:
    """每日寄语获取"""

    def __init__(self, session: requests.Session):
        self.session = session

    def get_daily_inspiration(self) -> str:
        """
        获取每日一句情话/寄语

        如果接口失败，则使用默认寄语。
        """

        url = (
            "https://api.lovelive.tools/"
            "api/SweetNothings/Serialization/Json"
        )

        try:

            log(
                "正在获取每日寄语..."
            )

            response = self.session.get(
                url,
                timeout=8
            )

            response.raise_for_status()

            data = response.json()

            if (
                isinstance(data, dict)
                and data.get("returnObj")
            ):

                return_obj = data["returnObj"]

                if (
                    isinstance(return_obj, list)
                    and len(return_obj) > 0
                ):

                    note = str(
                        return_obj[0]
                    ).strip()

                    if note:
                        log(
                            f"每日寄语：{note}"
                        )

                        return note

        except requests.RequestException as e:

            log(
                f"获取每日寄语网络失败：{e}"
            )

        except ValueError as e:

            log(
                f"每日寄语 JSON 解析失败：{e}"
            )

        except Exception as e:

            log(
                f"获取每日寄语失败：{e}"
            )

        # ----------------------------------------------------
        # 默认寄语
        # ----------------------------------------------------

        default_note = (
            "愿你的一天充满阳光和微笑！"
        )

        log(
            f"使用默认寄语：{default_note}"
        )

        return default_note


# ============================================================
# 天气报告主控制器
# ============================================================

class WeatherReporter:
    """天气报告主控制器"""

    def __init__(
        self,
        session: requests.Session
    ):

        self.weather_fetcher = (
            WeatherFetcher(session)
        )

        self.wechat_api = (
            WeChatAPI(session)
        )

        self.daily_inspiration = (
            DailyInspiration(session)
        )

    def report_weather(
        self,
        city: str
    ) -> bool:
        """
        执行完整天气报告流程
        """

        log(
            "========================================"
        )

        log(
            f"开始执行天气推送：{city}"
        )

        log(
            "========================================"
        )

        # ----------------------------------------------------
        # 1. 获取天气
        # ----------------------------------------------------

        weather_data = (
            self.weather_fetcher.fetch_weather_data(
                city
            )
        )

        if not weather_data:

            log(
                "天气数据获取失败，停止发送"
            )

            return False

        log(
            f"天气信息：{weather_data}"
        )

        # ----------------------------------------------------
        # 2. 获取微信 access_token
        # ----------------------------------------------------

        access_token = (
            self.wechat_api.get_access_token()
        )

        if not access_token:

            log(
                "无法获取 access_token，"
                "停止发送"
            )

            return False

        # ----------------------------------------------------
        # 3. 获取每日寄语
        # ----------------------------------------------------

        daily_note = (
            self.daily_inspiration
            .get_daily_inspiration()
        )

        # ----------------------------------------------------
        # 4. 发送微信消息
        # ----------------------------------------------------

        success = (
            self.wechat_api.send_weather_message(
                access_token,
                weather_data,
                daily_note
            )
        )

        if success:

            log(
                "天气报告发送完成！"
            )

        else:

            log(
                "天气报告发送失败！"
            )

        return success


# ============================================================
# 环境变量检查
# ============================================================

def check_environment() -> bool:
    """检查必要的环境变量"""

    required_env_vars = [
        "APP_ID",
        "APP_SECRET",
        "OPEN_ID",
        "TEMPLATE_ID"
    ]

    missing_vars = [
        var
        for var in required_env_vars
        if not os.environ.get(var, "").strip()
    ]

    if missing_vars:

        log(
            "错误：缺少必要的环境变量："
            + ", ".join(missing_vars)
        )

        log(
            "请在 GitHub Settings → "
            "Secrets and variables → Actions "
            "中配置这些变量。"
        )

        return False

    return True


# ============================================================
# 主函数
# ============================================================

def main() -> int:
    """主函数"""

    log(
        "========================================"
    )

    log(
        "微信天气推送服务启动"
    )

    log(
        "========================================"
    )

    # --------------------------------------------------------
    # 检查配置
    # --------------------------------------------------------

    if not check_environment():

        return 1

    # --------------------------------------------------------
    # 城市
    # --------------------------------------------------------

    city = CITY

    if not city:

        log(
            "错误：CITY 不能为空"
        )

        return 1

    log(
        f"目标城市：{city}"
    )

    # --------------------------------------------------------
    # 北京时间
    # --------------------------------------------------------

    now = datetime.datetime.now(
        ZoneInfo(TIMEZONE)
    )

    log(
        "北京时间："
        + now.strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    )

    # --------------------------------------------------------
    # 创建 Session
    # --------------------------------------------------------

    session = create_session()

    try:

        reporter = WeatherReporter(
            session
        )

        success = (
            reporter.report_weather(city)
        )

        if success:

            log(
                "程序执行成功"
            )

            return 0

        log(
            "程序执行失败"
        )

        return 1

    except KeyboardInterrupt:

        log(
            "程序被手动中断"
        )

        return 130

    except Exception as e:

        log(
            f"程序发生未处理异常：{e}"
        )

        return 1

    finally:

        session.close()


# ============================================================
# 程序入口
# ============================================================

if __name__ == "__main__":
    raise SystemExit(
        main()
    )
```
