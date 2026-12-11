"""纯字符串/数字格式化，无 Qt 依赖。"""

import re

_UNIT = {"B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "TiB": 1024 ** 4}


def parse_size(text: str) -> int:
    match = re.match(r"([\d.]+)\s*([A-Za-z]+)", text or "")
    if not match:
        return 0
    return int(float(match.group(1)) * _UNIT.get(match.group(2), 0))


def human_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{int(value)} B"


_MONTHS = {name: index for index, name in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def format_date(raw: str) -> str:
    """'Fri Dec 11 18:12:34 2026' -> '2026-12-11 18:12'。

    不能用 strptime：它按进程 locale 解析 %a/%b，中文环境下会失败。
    """
    match = re.match(r"[A-Za-z]{3}\s+([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):\d{2}\s+(\d{4})",
                     raw or "")
    if not match:
        return raw
    month_name, day, hour, minute, year = match.groups()
    month = _MONTHS.get(month_name)
    if not month:
        return raw
    return "%s-%02d-%02d %s:%s" % (year, month, int(day), hour, minute)


def split_names(value: str) -> list:
    value = (value or "").strip()
    if not value or value == "None":
        return []
    return value.split()
