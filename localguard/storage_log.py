"""Watch mounted USB volumes without opening user files or changing audit policy."""
from datetime import datetime
import os
import ctypes as c
from localguard import device_info as info_api
import struct
import threading
import time
import xml.etree.ElementTree as ET
import pywintypes
import win32api
import win32con as wc
import win32event as we
import win32evtlog as evt
import win32file as wf
from PySide6.QtCore import QThread, Signal

ERRORS = (pywintypes.error, OSError)
FILTER = 1 | 2 | 4 | 8 | 16 | 64 | 256


def volumes():
    result = {}
    mask = wf.GetLogicalDrives()
    for i in range(26):
        root = chr(65+i)+":\\"
        if not mask & (1<<i) or root[:2] == os.environ.get("SystemDrive","C:").upper():
            continue
        if info_api.deferred(root) or wf.GetDriveType(root) not in (2,3):
            continue
        try:
            disk=wf.CreateFile("\\\\.\\"+root[:2],0,7,None,3,0,None)
            try:
                desc = wf.DeviceIoControl(disk,0x2D1400,bytes(12),4096)
            finally:
                disk.Close()
            if len(desc)<32 or struct.unpack_from("<I",desc,28)[0]!=7:
                continue
            label,serial,*_ = win32api.GetVolumeInformation(root)
            result[root] = (label or "USB 存储",f"{serial & 0xffffffff:08X}")
        except ERRORS:
            continue
    return result


# CM_NOTIFY_FILTER_TYPE_DEVICEHANDLE. The union also holds WCHAR InstanceId[200].
class _Target(c.Union):
    _fields_=[("handle",c.c_void_p),("instance",c.c_wchar*200)]


class _Filter(c.Structure):
    _fields_=[("size",c.c_uint32),("flags",c.c_uint32),("kind",c.c_uint32),
              ("reserved",c.c_uint32),("target",_Target)]


_Callback=c.WINFUNCTYPE(c.c_uint32,c.c_void_p,c.c_void_p,c.c_uint32,c.c_void_p,c.c_uint32)
_cancel=c.WinDLL("kernel32").CancelIoEx
_cancel.argtypes=(c.c_void_p,c.c_void_p)
QUERY_REMOVE, QUERY_FAILED, REMOVE_PENDING, REMOVED = range(2,6)


class Watch:
    def __init__(self,root):
        self.root=root
        self.buffer=wf.AllocateReadBuffer(65536)
        self.ov=pywintypes.OVERLAPPED()
        self.ov.hEvent=we.CreateEvent(None,True,False,None)
        self.handle=wf.CreateFile(root,1,7,None,3,wc.FILE_FLAG_BACKUP_SEMANTICS|wc.FILE_FLAG_OVERLAPPED,None)
        self.lock=threading.Lock()
        self.registration=c.c_void_p()
        self.callback=_Callback(self.notify)
        self.pending=False
        self.logged_release=False
        self.removing=False
        self.final=[]
        spec=_Filter(size=c.sizeof(_Filter),kind=1)
        spec.target.handle=int(self.handle)
        try:
            with self.lock:
                rc=info_api.cm.CM_Register_Notification(c.byref(spec),None,self.callback,c.byref(self.registration))
                if rc:
                    raise OSError(f"无法注册安全弹出通知 ({rc})")
                self.arm()
        except Exception:
            self.close()
            raise

    def notify(self,registration,context,action,data,size):
        if action in (QUERY_REMOVE,REMOVE_PENDING,REMOVED):
            info_api.defer_probes(self.root)
            with self.lock:
                self.removing=True
                self.release()
        elif action==QUERY_FAILED:
            info_api.defer_probes(self.root,0)
        return 0

    def release(self):
        if self.handle is None:
            return
        try:
            if self.pending:
                # Notification arrives on a different thread from ReadDirectoryChangesW.
                _cancel(int(self.handle),None)
                try:
                    size=wf.GetOverlappedResult(self.handle,self.ov,True)
                    if size:
                        self.final=wf.FILE_NOTIFY_INFORMATION(self.buffer,size)
                except ERRORS:
                    pass
        finally:
            self.handle.Close()
            self.handle=None

    def arm(self):
        we.ResetEvent(self.ov.hEvent)
        wf.ReadDirectoryChangesW(self.handle,self.buffer,True,FILTER,self.ov)
        self.pending=True

    def read(self):
        with self.lock:
            if self.handle is None:
                changes,self.final=self.final,[]
                return changes
            if we.WaitForSingleObject(self.ov.hEvent,0)!=0:
                return []
            size=wf.GetOverlappedResult(self.handle,self.ov,False)
            self.pending=False
            changes=wf.FILE_NOTIFY_INFORMATION(self.buffer,size) if size else [(0,"")]
            self.arm()
            return changes

    def close(self):
        with self.lock:
            self.release()
        # Unregister waits for callbacks. Never call it inside notify or under lock.
        if self.registration.value:
            info_api.cm.CM_Unregister_Notification(self.registration)
            self.registration=c.c_void_p()


def file_rows(root,changes):
    actions={0:"缓冲溢出",1:"创建",2:"删除",3:"内容或属性变更",4:"重命名前",5:"重命名后"}
    prev=None
    for code,name in changes:
        if prev is not None:
            if code==5:
                yield "重命名",root+prev,root+name
                prev=None
                continue
            yield "重命名前",root+prev,""
            prev=None
        if code==4:
            prev=name
        else:
            yield actions.get(code,"其他变更"),root+name,""
    if prev is not None:
        yield "重命名前",root+prev,""


def security_row(xml,roots):
    doc=ET.fromstring(xml)
    data={d.get("Name"):d.text or "" for d in doc.findall(".//{*}Data")}
    path=data.get("ObjectName","")
    root=path[:3].upper()
    if root not in roots or data.get("ObjectType")!="File":
        return None
    mask=int(data.get("AccessMask") or "0",0)
    labels=[name for bit,name in ((1,"读取/列目录"),(2,"写入/创建"),(4,"追加"),(32,"执行/遍历"),
                                  (64,"删除子项"),(256,"写属性"),(65536,"删除"),(262144,"改权限"),
                                  (524288,"改所有者")) if mask & bit]
    denied=doc.findtext(".//{*}EventID")=="4656"
    detail="、".join(labels) or hex(mask)
    proc=data.get("ProcessName","")
    user=data.get("SubjectUserName","")
    stamp=doc.find(".//{*}TimeCreated")
    when=datetime.fromisoformat(stamp.get("SystemTime")).astimezone().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    return when,root,"拒绝访问" if denied else "系统访问",path,"",f"{detail} | {user} | {proc}"


class StorageMonitor(QThread):
    batch=Signal(object,str)

    def __init__(self,parent):
        super().__init__(parent)
        dbfile=parent.db.execute("PRAGMA database_list").fetchone()[2]
        self.exclude={os.path.normcase(os.path.abspath(dbfile)+ext) for ext in ("","-journal","-wal","-shm")} if dbfile else set()
        self.halt=threading.Event()
        self.wake=threading.Event()
        self.pause=threading.Event()
        self.released=threading.Event()
        self.tail=[]

    def stop(self):
        self.halt.set()
        self.wake.set()
        self.wait()
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(self.parent(),QEvent.MetaCall)
        if self.tail:
            self.parent().store_batch(self.tail,"文件监控已停止")
            self.tail=[]

    def run(self):
        watchers={}
        roots={}
        rows=[]
        event=we.CreateEvent(None,False,False,None)
        sub=None
        last=None
        scan_at=0
        def add(root,action,path="",dest="",detail="",when=None):
            if path and os.path.normcase(path) in self.exclude:
                return
            name,serial=roots[root]
            rows.append((when or datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                         action,path or root,dest,root,name,serial,detail))
        try:
            try:
                query="*[System[(EventID=4663 or (EventID=4656 and band(Keywords,4503599627370496)))]]"
                sub=evt.EvtSubscribe("Security",evt.EvtSubscribeToFutureEvents,Query=query,SignalEvent=event)
            except ERRORS:
                pass
            while not self.halt.is_set():
                now=time.monotonic()
                if now>=scan_at or self.wake.is_set():
                    self.wake.clear()
                    scan_at=now+1
                    current={} if self.pause.is_set() else volumes()
                    for root in list(roots):
                        if not self.pause.is_set() and info_api.deferred(root):
                            continue
                        if current.get(root)!=roots[root] or self.pause.is_set():
                            if root in watchers:
                                watch=watchers.pop(root)
                                try:
                                    for args in file_rows(root,watch.read()):
                                        add(root,*args)
                                except ERRORS:
                                    add(root,"连接中断",detail="未能读取最后一批变更")
                                watch.close()
                            add(root,"暂停监听" if self.pause.is_set() else "卷离线")
                            del roots[root]
                    if self.pause.is_set():
                        self.released.set()
                    else:
                        self.released.clear()
                        for root,info in current.items():
                            if info_api.deferred(root):
                                continue
                            fresh=root not in roots
                            roots[root]=info
                            if root in watchers and watchers[root].removing:
                                old=watchers.pop(root)
                                old.close()
                                for args in file_rows(root,old.read()):
                                    add(root,*args)
                            if root not in watchers:
                                try:
                                    watchers[root]=Watch(root)
                                    add(root,"开始监听")
                                except ERRORS as exc:
                                    if fresh:
                                        add(root,"监听失败",detail=str(exc))
                for root,watch in list(watchers.items()):
                    try:
                        if watch.removing and not watch.logged_release:
                            watch.logged_release=True
                            add(root,"释放监听",detail="系统请求移除设备")
                        for args in file_rows(root,watch.read()):
                            add(root,*args)
                    except ERRORS as exc:
                        add(root,"监听中断",detail=str(exc))
                        watchers.pop(root,watch).close()
                if sub is not None:
                    try:
                        for record in evt.EvtNext(sub,128,0,0) or ():
                            if roots:
                                entry=security_row(evt.EvtRender(record,evt.EvtRenderEventXml),roots)
                                if entry:
                                    stamp,root,*fields=entry
                                    add(root,*fields,when=stamp)
                    except pywintypes.error as exc:
                        if exc.winerror not in (259,1460):
                            sub=None
                    except (ValueError,ET.ParseError,AttributeError):
                        for root in roots:
                            add(root,"审计解析失败")
                state="磁盘控制中 · 暂停监听" if self.pause.is_set() else f"USB 卷 {sum(not w.removing for w in watchers.values())}/{len(roots)}"
                if any(w.removing for w in watchers.values()):
                    state+=" · 正在释放设备"
                state+=" · "+("已订阅系统审计" if sub is not None else "无系统审计权限或未启用")
                if rows or last!=state:
                    self.batch.emit(rows,state)
                    rows=[]
                    last=state
                self.wake.wait(.08)
        finally:
            for root,watch in watchers.items():
                try:
                    for _ in range(8):
                        changes=watch.read()
                        if not changes:
                            break
                        for args in file_rows(root,changes):
                            add(root,*args)
                except ERRORS:
                    add(root,"监听中断")
                finally:
                    watch.close()
                add(root,"停止监听")
            self.tail=rows
            self.released.set()
