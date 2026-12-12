"""PA-uninstaller — 图形化卸载已安装的软件包（后端：pacman / apt）。

包内布局：
    core/     与界面无关的基础设施（格式化、缩放、提权、缓存路径、线程）
    backends/ 包管理器后端（pacman / apt）
    ui/       Qt5 前端：图标、表格模型、对话框、主窗口
    ui_gtk/   GTK3 前端（兜底，没装 PyQt5 也能用）
"""

APP_NAME = "PA-uninstaller"
APP_VERSION = "1.4.0"
REPO_OWNER = "Asunano"
REPO_NAME = "PA-uninstaller"
REPO_URL = "https://github.com/Asunano/PA-uninstaller"
RELEASES_URL = REPO_URL + "/releases"
API_LATEST = "https://api.github.com/repos/Asunano/PA-uninstaller/releases/latest"
API_TAGS = "https://api.github.com/repos/Asunano/PA-uninstaller/tags"

__version__ = APP_VERSION


