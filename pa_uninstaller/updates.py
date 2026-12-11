"""GitHub 更新检查。"""

import json
import re
import urllib.error
import urllib.request

from PyQt5.QtCore import QThread, pyqtSignal

from . import API_LATEST, API_TAGS, APP_NAME, APP_VERSION, RELEASES_URL

class UpdateChecker(QThread):
    """查 GitHub 的最新 release / tag，纯标准库，超时 8 秒。"""

    checked = pyqtSignal(object)

    def _fetch(self, url):
        request = urllib.request.Request(url, headers={
            "User-Agent": "%s/%s" % (APP_NAME, APP_VERSION),
            "Accept": "application/vnd.github+json",
        })
        with urllib.request.urlopen(request, timeout=8) as response:
            return json.load(response)

    def run(self):
        try:
            try:
                data = self._fetch(API_LATEST)
                tag = data.get("tag_name", "")
                url = data.get("html_url") or RELEASES_URL
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
                tags = self._fetch(API_TAGS)
                if not tags:
                    self.checked.emit({"error": "仓库里还没有 release 或 tag"})
                    return
                tag = tags[0].get("name", "")
                url = RELEASES_URL
            self.checked.emit({"tag": tag.lstrip("vV"), "url": url})
        except Exception as exc:  # noqa: BLE001
            self.checked.emit({"error": str(exc)})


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
