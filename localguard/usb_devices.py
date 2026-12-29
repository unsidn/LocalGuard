import ctypes as c
from localguard import ports
from localguard.device_info import USBScan, parents, volume_details, device_id

cm = c.WinDLL("cfgmgr32")
uint = c.c_uint32


_cache = {}
CLASSES = {"mouse":"鼠标", "keyboard":"键盘", "diskdrive":"存储设备", "usbstore":"存储设备",
           "camera":"摄像头", "image":"图像设备", "media":"音频设备", "net":"网络适配器",
           "printer":"打印机", "printqueue":"打印机", "ports":"串口设备", "wpd":"便携设备",
           "bluetooth":"蓝牙适配器", "biometric":"生物识别设备", "smartcardreader":"读卡器"}


def device_type(node, driver, compatible, disks=None):
    if driver.lower()=="usb" and "CLASS_09" in compatible.upper():
        return "集线器"
    classes = {driver.lower()}
    todo = [(node,0)]
    seen = set()
    while todo and len(seen)<64:
        parent, depth = todo.pop()
        child = uint()
        rc = cm.CM_Get_Child(c.byref(child),parent,0)
        while not rc and child.value not in seen and len(seen)<64:
            seen.add(child.value)
            data = c.create_unicode_buffer(128)
            length = uint(c.sizeof(data))
            if not cm.CM_Get_DevNode_Registry_PropertyW(child,8,None,data,c.byref(length),0):
                cls = data.value.lower()
                classes.add(cls)
                if cls=="diskdrive" and disks is not None:
                    disk_id=device_id(child)
                    if disk_id:
                        disks.append(disk_id)
                if depth<3 and cls!="usb":
                    todo.append((uint(child.value),depth+1))
            rc = cm.CM_Get_Sibling(c.byref(child),uint(child.value),0)
    types = list(dict.fromkeys(v for k,v in CLASSES.items() if k in classes))
    if types:
        return " / ".join(types)
    for code,title in [("03&SUBCLASS_01&PROT_02","鼠标"),("03&SUBCLASS_01&PROT_01","键盘"),
                       ("08","存储设备"),("09","集线器"),("0E","视频设备"),("01","音频设备")]:
        if "&CLASS_"+code in compatible.upper().replace(chr(92),"&"):
            return title
    return "输入设备" if "hidclass" in classes else "USB 设备"


def scan():
    # CM_GETIDLIST_FILTER_ENUMERATOR | CM_GETIDLIST_FILTER_PRESENT
    size = uint()
    def check(rc):
        if rc:
            raise OSError(f"Windows 设备查询失败 (CONFIGRET {rc})")
    check(cm.CM_Get_Device_ID_List_SizeW(c.byref(size), "USB", 0x101))
    buf = c.create_unicode_buffer(max(2, size.value))
    check(cm.CM_Get_Device_ID_ListW("USB", buf, len(buf), 0x101))
    devices = USBScan()
    for key in buf[:].split("\0"):
        if not key.upper().startswith("USB\\VID_"):
            continue
        node = uint()
        check(cm.CM_Locate_DevNodeW(c.byref(node), key, 0))

        def prop(code):
            data = c.create_unicode_buffer(2048)
            length = uint(c.sizeof(data))
            if not cm.CM_Get_DevNode_Registry_PropertyW(node, code, None, data, c.byref(length), 0):
                return data.value
            return ""

        # Skip composite functions and fixed devices such as built-in cameras.
        if "&MI_" in key.upper().split(chr(92))[1]:
            continue
        caps, length = uint(), uint(4)
        rc = cm.CM_Get_DevNode_Registry_PropertyW(node, 16, None, c.byref(caps), c.byref(length), 0)
        if not rc and not caps.value & 4:
            continue
        port = prop(14)
        hardware=key.split(chr(92))[1]
        if key not in _cache:
            info=ports.usb_info(node,hardware)
            if info[1] or info[2]:
                _cache[key]=info
        else:
            info=_cache[key]
        connector,manufacturer,product,serial=info
        driver=prop(8) or "未知"
        disks=[]
        category=device_type(node,driver,prop(3),disks)
        devices.metadata[key]=dict(parents=parents(node),serial=serial,location=port,
                                   volumes=volume_details(disks) if disks else [])
        fields=[connector,driver,"类型="+category,"厂商="+(manufacturer or "未知")]
        if port:
            fields.append(port)
        devices[key]=(product or prop(13) or prop(1) or hardware," · ".join(fields))
    for key in _cache.keys()-devices.keys():
        del _cache[key]
    return devices


def describe(kind):
    port,*parts=kind.split(" · ")
    fields=dict(part.split("=",1) for part in parts if "=" in part)
    fallback={"供电":"外部电源","以太网":"网络链路","耳机口":"耳机","耳机":"耳机",
              "USB":"USB 设备","Type-C":"USB 设备","规则":"规则"}
    return fields.get("厂商","未知"),fields.get("类型",fallback.get(port,"显示器"))
