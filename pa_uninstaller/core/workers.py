"""后台线程：加载包列表、预热图标。"""

from PyQt5.QtCore import QThread, pyqtSignal

from ..backends.base import normalize_package
from ..ui.icons import icon_file


class PackageLoader(QThread):
    """在后台调用当前后端的 fetch()，窗口先画出来再等结果。"""

    loaded = pyqtSignal(object, object)     # (payload, error_message)

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.backend = backend

    def run(self):
        try:
            payload = self.backend.fetch()
            for pkg in payload.get("packages", []):
                normalize_package(pkg)
            self.loaded.emit(payload, None)
        except Exception as exc:  # noqa: BLE001
            self.loaded.emit(None, str(exc))


class IconWarmup(QThread):
    """后台把 SVG 图标转成 PNG，完成后通知主线程重绘。"""

    finished_warmup = pyqtSignal()

    def __init__(self, specs, parent=None):
        super().__init__(parent)
        self.specs = list(specs)

    def run(self):
        for spec in self.specs:
            try:
                icon_file(spec)
            except Exception:  # noqa: BLE001
                pass
        self.finished_warmup.emit()
