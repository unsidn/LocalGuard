import ctypes as c
import struct
import winreg as reg
from uuid import UUID

U = c.c_uint32
kernel = c.WinDLL("kernel32")
ip = c.WinDLL("iphlpapi")


def power():
    status = (c.c_ubyte * 12)()
    if not kernel.GetSystemPowerStatus(status) or status[0] > 1:
        raise OSError("供电未知")
    return {"POWER:AC": ("外部电源", "供电 · 接口未区分")} if status[0] else {}


class Interface(c.Structure):
    # MIB_IF_ROW2 through MediaConnectState, followed by GUID, link and traffic counters.
    _fields_ = [("luid", c.c_uint64), ("index", U), ("guid", c.c_byte*16),
                ("alias", c.c_wchar*257), ("description", c.c_wchar*257),
                ("addr_len", U), ("addresses", c.c_byte*64), ("mtu", U),
                ("kind", U), ("tunnel", U), ("media", U), ("physical", U),
                ("access", U), ("direction", U), ("flags", c.c_ubyte),
                ("oper", U), ("admin", U), ("link", U), ("tail", c.c_byte*184)]


def ethernet():
    table = c.c_void_p()
    rc = ip.GetIfTable2(c.byref(table))
    if rc:
        raise c.WinError(rc)
    try:
        count = U.from_address(table.value).value
        rows = (Interface*count).from_address(table.value + 8)
        wired = [r for r in rows if r.kind == 6 and r.flags & 1 and not r.flags & 2]
        if not wired or any(r.link == 0 or r.admin != 1 for r in wired):
            raise OSError("网口未知")
        return {"LAN:"+str(UUID(bytes_le=bytes(r.guid))): (r.description, "以太网 · "+r.alias)
                for r in wired if r.link == 1}
    finally:
        ip.FreeMibTable(table)


def value(key, name):
    try:
        return reg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return None


def headphones():
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
    found = {}
    supported = False
    with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, path) as root:
        for i in range(reg.QueryInfoKey(root)[0]):
            guid = reg.EnumKey(root, i)
            with reg.OpenKey(root, guid) as endpoint, reg.OpenKey(endpoint, "Properties") as props:
                if value(props, "{a45c254e-df1c-4efd-8020-67d146a850e0},24") not in ("HDAUDIO", "INTELAUDIO"):
                    continue
                if value(props, "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},0") not in (3, 5):
                    continue
                state = value(endpoint, "DeviceState")
                if state is None or state & 15 not in (1, 8):
                    continue
                supported = True
                if state & 1:
                    found["JACK:"+guid] = (value(props, "{b3f8fa53-0004-438e-9003-51a46e139bfc},6") or "耳机", "耳机口 · 音频端点")
    if not supported:
        raise OSError("无耳机检测信号")
    return found


def usb_strings(handle, index, hardware):
    # USB_DESCRIPTOR_REQUEST, followed by the descriptor returned by the hub.
    def descriptor(kind, number=0, language=0):
        buf = c.create_string_buffer(12 + 255)
        struct.pack_into("<IBBHHH", buf, 0, index, 128, 6, kind*256+number, language, 255)
        size = U()
        if not kernel.DeviceIoControl(handle, 0x220410, buf, len(buf), buf, len(buf),
                                      c.byref(size), None):
            return b""
        data = buf.raw[12:size.value]
        if len(data)<2 or data[1]!=kind or not 2<=data[0]<=len(data):
            return b""
        return data[:data[0]]

    device = descriptor(1)
    if len(device)<18:
        return "", "", ""
    vid,pid = struct.unpack_from("<HH", device, 8)
    if f"VID_{vid:04X}&PID_{pid:04X}" not in hardware.upper():
        return "", "", ""
    langs = descriptor(3)
    lang = int.from_bytes(langs[2:4], "little") or 0x409

    def string(i):
        if not i:
            return ""
        raw = descriptor(3, i, lang)[2:].decode("utf-16-le","replace")
        return " ".join("".join(x for x in raw if x.isprintable()).split()).replace("·","-")[:96]

    return string(device[14]),string(device[15]),string(device[16])


def usb_info(node, hardware):
    # Query the parent USB hub about this downstream port.
    cm = c.windll.cfgmgr32
    parent, index, length = U(), U(), U(4)
    name = c.create_unicode_buffer(256)
    paths = c.create_unicode_buffer(4096)
    hub = UUID("f18a0e88-c30c-11d0-8815-00a0c906bed8").bytes_le
    if (cm.CM_Get_Parent(c.byref(parent), node, 0)
            or cm.CM_Get_Device_IDW(parent, name, len(name), 0)
            or cm.CM_Get_DevNode_Registry_PropertyW(node, 29, None, c.byref(index), c.byref(length), 0)
            or cm.CM_Get_Device_Interface_ListW(hub, name, paths, len(paths), 0, 0)
            or not paths.value):
        return "USB", "", "", ""
    kernel.CreateFileW.restype = c.c_void_p
    handle = c.c_void_p(kernel.CreateFileW(paths.value, 0, 3, None, 3, 0, None))
    if handle.value == c.c_void_p(-1).value:
        return "USB", "", "", ""
    try:
        buf = (U*512)(index.value)
        manufacturer, product, serial = usb_strings(handle,index.value,hardware)
        if kernel.DeviceIoControl(handle, 0x220458, buf, c.sizeof(buf), buf, c.sizeof(buf),
                                  c.byref(length), None) and length.value >= 12 and buf[2] & 8:
            return "Type-C", manufacturer, product, serial
        return "USB", manufacturer, product, serial
    finally:
        kernel.CloseHandle(handle)
