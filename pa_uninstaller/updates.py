"""GitHub 更新检查。

`fetch_latest()` 是纯标准库实现，任何线程都能调（GTK 前端用它）；
`UpdateChecker` 只是给 Qt 前端套了一层 QThread 外壳，没装 PyQt5 时不存在。
"""

import json
import re
import urllib.error
import urllib.request

from . import API_LATEST, API_TAGS, APP_NAME, APP_VERSION, RELEASES_URL


def _fetch_json(url):
    request = urllib.request.Request(url, headers={
        "User-Agent": "%s/%s" % (APP_NAME, APP_VERSION),
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.load(response)


def fetch_latest():
    """返回 {"tag": ..., "url": ...} 或 {"error": ...}，不抛异常。"""
    try:
        try:
            data = _fetch_json(API_LATEST)
            tag = data.get("tag_name", "")
            url = data.get("html_url") or RELEASES_URL
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            tags = _fetch_json(API_TAGS)
            if not tags:
                return {"error": "仓库里还没有 release 或 tag"}
            tag = tags[0].get("name", "")
            url = RELEASES_URL
        return {"tag": tag.lstrip("vV"), "url": url}
    except Exception as exc:  # noqa: BLE001 - 网络问题一律降级成文案
        return {"error": str(exc)}


def version_tuple(text):
    parts = []
    for chunk in re.split(r"[.\-_+]", text):
        if chunk.isdigit():
            parts.append(int(chunk))
        else:
            parts.append(chunk)
    return tuple(parts)


def is_newer(candidate, current=APP_VERSION):
    try:
        return version_tuple(candidate) > version_tuple(current)
    except TypeError:
        return candidate != current


try:                                    # Qt 前端在时装上这层壳
    from PyQt5.QtCore import QThread, pyqtSignal
except ImportError:                     # GTK 前端 / 纯 CLI 环境下不需要
    QThread = None
    pyqtSignal = None


if QThread is not None:

    class UpdateChecker(QThread):
        """查 GitHub 的最新 release / tag，纯标准库，超时 8 秒。"""

        checked = pyqtSignal(object)

        def run(self):
            self.checked.emit(fetch_latest())
