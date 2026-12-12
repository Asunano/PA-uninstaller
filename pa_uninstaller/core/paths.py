"""缓存目录布局。"""

import os

CACHE_HOME = os.path.join(
    os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "pa-uninstaller")
ICON_CACHE_DIR = os.path.join(CACHE_HOME, "icons")
DB_CACHE_FILE = os.path.join(CACHE_HOME, "localdb.json")          # pacman 本地库
DB_CACHE_VERSION = 2
APT_CACHE_FILE = os.path.join(CACHE_HOME, "aptdb.json")           # dpkg 数据库
APT_CACHE_VERSION = 1
