"""后台线程：加载包列表、预热图标。"""

from PyQt5.QtCore import QThread, pyqtSignal

from ..backends.pacman import (
    _db_entries,
    _db_fingerprint,
    _scan_local_db_uncached,
    load_packages,
    read_db_cache,
    write_db_cache,
)
from ..ui.icons import icon_file

class PackageLoader(QThread):
    """后台跑 pacman -Qi + 扫本地库，窗口先画出来再等结果。"""

    loaded = pyqtSignal(object, object)     # (payload, error_message)

    def run(self):
        try:
            entries = _db_entries()
            fingerprint = _db_fingerprint(entries) if entries else [0, 0]
            cached = read_db_cache(fingerprint) if entries else None
            if cached is not None and cached.get("packages"):
                self.loaded.emit(cached, None)
                return

            packages = load_packages()
            icons, desktop, index = _scan_local_db_uncached(entries)
            payload = {"packages": packages, "icons": icons,
                       "desktop": desktop, "index": index}
            if entries:
                write_db_cache(fingerprint, packages, icons, desktop, index)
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
