"""卸载后常见残留路径模板（与包管理器无关）。"""

HOME_LEFTOVERS = (".config/{n}", ".local/share/{n}", ".local/state/{n}", ".cache/{n}", ".{n}")


SYSTEM_LEFTOVERS = (
    "/etc/{n}",
    "/var/lib/{n}",
    "/var/cache/{n}",
    "/var/log/{n}",
    "/opt/{n}",
    "/usr/lib/{n}",
    "/usr/share/{n}",
    "/usr/local/lib/{n}",
    "/usr/local/share/{n}",
)
