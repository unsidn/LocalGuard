"""Windows display connectors, including connected targets outside the active desktop."""
import ctypes as c

user = c.WinDLL("user32")
U = c.c_uint32
PORTS = {0: "VGA", 1: "S-Video", 2: "Composite", 3: "Component",
         4: "DVI", 5: "HDMI", 6: "D-JPN", 8: "D 端子", 9: "SDI",
         10: "DisplayPort", 12: "UDI", 14: "SDTV", 16: "USB 显示",
         18: "DisplayPort (USB4)"}


class Path(c.Structure):
    _fields_ = [("source", U*5), ("adapter", U*2), ("id", U), ("mode", U),
                ("technology", U), ("rotation", U), ("scaling", U),
                ("refresh", U*2), ("ordering", U), ("available", U),
                ("status", U), ("flags", U)]


class Target(c.Structure):
    _fields_ = [("type", U), ("size", U), ("adapter", U*2), ("id", U),
                ("flags", U), ("technology", U), ("edid", U), ("connector", U),
                ("name", c.c_wchar*64), ("path", c.c_wchar*128)]


def paths():
    # QDC_ALL_PATHS may enumerate multiple sources for the same physical output.
    n, m = U(), U()
    for _ in range(3):
        rc = user.GetDisplayConfigBufferSizes(1, c.byref(n), c.byref(m))
        if rc:
            raise c.WinError(rc)
        items = (Path*n.value)()
        modes = (c.c_uint64*(8*m.value))()
        rc = user.QueryDisplayConfig(1, c.byref(n), items, c.byref(m), modes, None)
        if rc == 122:
            continue
        if rc:
            raise c.WinError(rc)
        return items[:n.value]
    raise c.WinError(122)


def displays():
    found = {}
    seen = set()
    for p in paths():
        key = (*p.adapter, p.id)
        if not p.available or key in seen:
            continue
        t = Target(2, c.sizeof(Target), p.adapter, p.id)
        rc = user.DisplayConfigGetDeviceInfo(c.byref(t))
        if rc:
            raise c.WinError(rc)
        seen.add(key)
        port = PORTS.get(t.technology) or PORTS.get(p.technology)
        if port:
            identity = t.path or f"{key}-{t.edid}"
            found[f"{port}:{identity}"] = (t.name or "外接显示器", port)
    return found
