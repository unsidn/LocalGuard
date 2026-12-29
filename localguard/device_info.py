"""USB parent paths and storage volume association, read only."""
import ctypes as c
from uuid import UUID
import struct
import time
import shutil
import win32file as wf
import win32api
import pywintypes

cm = c.WinDLL("cfgmgr32")
U = c.c_uint32


_probe_after={}


def defer_probes(root,seconds=6):
    _probe_after[root]=time.monotonic()+seconds


def deferred(root=None):
    now=time.monotonic()
    if root is None:
        return any(t>now for t in _probe_after.copy().values())
    return _probe_after.get(root,0)>now


class USBScan(dict):
    def __init__(self):
        super().__init__()
        self.metadata = {}


def prop(node, code):
    data=c.create_unicode_buffer(512)
    size=U(c.sizeof(data))
    if not cm.CM_Get_DevNode_Registry_PropertyW(node,code,None,data,c.byref(size),0):
        return data.value
    return ""


def device_id(node):
    buf=c.create_unicode_buffer(512)
    if not cm.CM_Get_Device_IDW(node,buf,len(buf),0):
        return buf.value
    return ""


def parents(node):
    path=[]
    for _ in range(16):
        parent=U()
        if cm.CM_Get_Parent(c.byref(parent),node,0):
            break
        key=device_id(parent)
        if not key.upper().startswith("USB\\"):
            break
        root=key.upper().startswith("USB\\ROOT_HUB")
        hub=prop(parent,5).upper().startswith("USBHUB")
        title=prop(parent,13) or prop(parent,1) or "USB 节点"
        path.append([key,title,"根集线器" if root else "集线器" if hub else "USB 节点"])
        node=parent
    return path[::-1]


def disk_number(path):
    handle=wf.CreateFile(path,0,7,None,3,0,None)
    try:
        kind,number,_=struct.unpack("<III",wf.DeviceIoControl(handle,0x2D1080,None,12))
        return number if kind==7 and number!=0xffffffff else None
    finally:
        handle.Close()


def disk_paths(nodes):
    guid=UUID("53f56307-b6bf-11d0-94f2-00a0c91efb8b").bytes_le
    for key in nodes:
        paths=c.create_unicode_buffer(4096)
        if not cm.CM_Get_Device_Interface_ListW(guid,key,paths,len(paths),0,0):
            yield from filter(None,paths[:].split("\0"))


def volume_details(nodes):
    if deferred():
        return []
    numbers=set()
    for path in disk_paths(nodes):
        try:
            number=disk_number(path)
            if number is not None:
                numbers.add(number)
        except (OSError,pywintypes.error,struct.error):
            continue
    if not numbers:
        return []
    result=[]
    mask=wf.GetLogicalDrives()
    for i in range(26):
        if deferred():
            break
        if not mask & (1<<i):
            continue
        root=chr(65+i)+":\\"
        try:
            if wf.GetDriveType(root) not in (2,3):
                continue
            path="\\\\.\\"+root[:2]
            number=disk_number(path)
            if number not in numbers:
                continue
            name,serial,_,_,fs=win32api.GetVolumeInformation(root)
            usage=shutil.disk_usage(root)
            if disk_number(path)==number:
                result.append(dict(root=root,label=name,fs=fs,total=usage.total,
                                   free=usage.free,serial=f"{serial & 0xffffffff:08X}"))
        except (OSError,pywintypes.error,struct.error):
            continue
    return result
