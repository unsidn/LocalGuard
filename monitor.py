import ctypes as c
import sqlite3
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QApplication,QDialog,QFileDialog,QMessageBox,QVBoxLayout,QSystemTrayIcon)
import csv
import sys
from dashboard import Dashboard, table, button
import ports
from display_ports import displays

cm = c.WinDLL("cfgmgr32")
uint = c.c_uint32


def scan():
    # CM_GETIDLIST_FILTER_ENUMERATOR | CM_GETIDLIST_FILTER_PRESENT
    size = uint()
    def check(rc):
        if rc:
            raise OSError(f"Windows 设备查询失败 (CONFIGRET {rc})")
    check(cm.CM_Get_Device_ID_List_SizeW(c.byref(size), "USB", 0x101))
    buf = c.create_unicode_buffer(max(2, size.value))
    check(cm.CM_Get_Device_ID_ListW("USB", buf, len(buf), 0x101))
    devices = {}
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
        kind = ports.connector(node) + " · " + (prop(8) or "未知")
        if port:
            kind += " · " + port
        devices[key] = (prop(13) or prop(1) or key.split(chr(92))[1], kind)
    return devices


def changes(old, new, now):
    if old is None:
        return []
    return [(now, action, *src[key], key)
            for action, src, other in [("移除", old, new), ("接入", new, old)]
            for key in sorted(src.keys() - other.keys())]


def connect(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS events(time TEXT, action TEXT, name TEXT, kind TEXT, device TEXT)")
    return db


class Panel(Dashboard):
    def __init__(self,db):
        super().__init__()
        self.setObjectName("main")
        self.db=db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS preferences(name TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE IF NOT EXISTS trusted(device TEXT PRIMARY KEY,name TEXT,added TEXT);
            CREATE TABLE IF NOT EXISTS appearance(id INTEGER PRIMARY KEY,dark INTEGER,accent TEXT);
            CREATE INDEX IF NOT EXISTS events_time ON events(time);
        """)
        self.trusted={r[0] for r in db.execute("SELECT device FROM trusted")}
        self.old={}
        self.sources={}
        self.pending={}
        self.failed=[]
        self.session_trust=set()
        self.build()
        self.poll()
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(2000)

    @staticmethod
    def identifiable(key):
        return key.upper().startswith("USB\\") or ":\\\\?\\" in key

    def trust_state(self, key):
        if key.startswith(("POWER:", "LAN:")):
            return "默认信任"
        if not self.identifiable(key):
            return "本次信任" if key in self.session_trust else "陌生"
        return "已信任" if key in self.trusted else "陌生"


    def decision(self,key):
        info=self.old.get(key)
        if not info:
            return
        approve=self.trust_state(key)=="陌生"
        persistent=self.identifiable(key)
        detail="撤销对该设备的信任？"
        if approve:
            detail=("信任此 Windows 实例 ID？同型号设备可能共用标识。" if persistent else
                    "无法确认设备身份。仅信任本次连接？检测到断开或退出后失效。")
        box=QMessageBox(self)
        box.setWindowTitle("确认信任" if approve else "撤销信任")
        box.setTextFormat(Qt.PlainText)
        box.setText("\n".join([*info,key,"",detail]))
        box.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec()!=QMessageBox.Yes or self.old.get(key) is not info:
            return
        self.set_trust(key,approve)

    def set_trust(self,key,approve):
        if key.startswith(("POWER:","LAN:")):
            return
        if not approve:
            with self.db:
                self.db.execute("DELETE FROM trusted WHERE device=?",(key,))
            self.trusted.discard(key)
            self.session_trust.discard(key)
        elif self.identifiable(key):
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO trusted VALUES (?,?,datetime('now','localtime'))",(key,self.old[key][0]))
            self.trusted.add(key)
        else:
            self.session_trust.add(key)
        self.render_live()
        self.update_stats()

    def list_trusted(self):
        win=QDialog(self)
        win.setWindowTitle("信任名单")
        win.resize(810,410)
        layout=QVBoxLayout(win)
        t=table(["设备","添加时间","实例 ID","操作"],[180,165,0,120])
        layout.addWidget(t)
        def reload():
            records=self.db.execute("SELECT device,name,added FROM trusted ORDER BY added DESC").fetchall()
            records.extend((k,self.old[k][0],"仅本次连接") for k in self.session_trust)
            t.setRowCount(0)
            t.setRowCount(len(records))
            for r,(key,name,added) in enumerate(records):
                for c,text in enumerate((name,added,key)):
                    self.cell(t,r,c,text)
                self.inline(t,r,3,button("撤销信任",lambda checked=False,k=key:revoke(k),"link"))
        def revoke(key):
            self.set_trust(key,False)
            reload()
        reload()
        win.exec()
        win.deleteLater()

    def update_stats(self):
        now=datetime.now()
        self.clock.setText("最近更新   "+now.strftime("%H:%M:%S"))
        self.status_style()
        self.overlay.stats(len(self.old),now.strftime("%Y-%m-%d"),len(self.unknown),self.failed)

    def poll(self):
        try:
            new, failed, pending = {}, [], {}
            for label, reader in (("USB", scan), ("显示接口", displays), ("供电", ports.power),
                                  ("网口", ports.ethernet), ("耳机", ports.headphones)):
                try:
                    pending[label] = reader()
                except OSError:
                    failed.append(label)
                    new.update(self.sources.get(label, {}))
                else:
                    new.update(pending[label])
            self.update_tiles(pending)
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            rows = [row for label, data in pending.items()
                    for row in changes(self.sources.get(label), data, now)]
            rows = [(ts, "陌生接入" if action == "接入" and self.trust_state(key) == "陌生" else action,
                     name, kind, key) for ts, action, name, kind, key in rows]
            if rows:
                with self.db:
                    self.db.executemany("INSERT INTO events VALUES (?,?,?,?,?)", rows)
                self.refresh()
                if self.sound.isChecked():
                    QApplication.beep()
            self.failed=failed
            self.pending=pending
            if new!=self.old:
                previous=self.unknown
                self.session_trust.intersection_update(new)
                self.old=new
                self.render_live()
                added=self.unknown-previous
                if added:
                    self.tray.showMessage("LocalGuard · 发现陌生设备","、".join(new[k][0] for k in added)[:150],QSystemTrayIcon.Warning)
            self.sources.update(pending)
            self.update_stats()
        except (OSError, sqlite3.Error) as exc:
            self.failed=[str(exc)]
            self.status_style()
            self.overlay.setText("监控异常 · 正在重试")

    def export(self):
        path,_=QFileDialog.getSaveFileName(self,"导出全部记录","LocalGuard.csv","CSV (*.csv)")
        if not path:
            return
        try:
            with open(path,"w",encoding="utf-8-sig",newline="") as out:
                writer=csv.writer(out)
                writer.writerow(["时间","事件","设备名称","接口 / 类别","设备实例 ID"])
                for row in self.db.execute("SELECT * FROM events ORDER BY rowid DESC"):
                    writer.writerow(["'"+s if s.lstrip().startswith(("=","+","-","@")) else s for s in row])
        except (OSError,sqlite3.Error) as exc:
            QMessageBox.warning(self,"导出失败",str(exc))


if __name__=="__main__":
    from PySide6.QtGui import QIcon
    c.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LocalGuard.Desktop.Monitor")
    import os
    testing="--self-test" in sys.argv
    if testing:
        os.environ["QT_QPA_PLATFORM"]="offscreen"
    app=QApplication(sys.argv)
    app.setApplicationName("LocalGuard")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("LocalGuard.ico"))))
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    if testing:
        db=connect(":memory:")
    elif getattr(sys,"frozen",False):
        folder=Path(os.environ["LOCALAPPDATA"])/"LocalGuard"
        folder.mkdir(parents=True,exist_ok=True)
        db=connect(folder/"events.db")
    else:
        db=connect(Path(__file__).with_name("events.db"))
    panel=Panel(db)
    if testing:
        from settings_ui import Settings
        panel.timer.stop()
        panel.poll()
        dialog=Settings(panel,1)
        dialog.buttons["bl"].click()
        dialog.reject()
        ok=(not app.windowIcon().isNull() and all(not tile[0].pixmap().isNull() for tile in panel.tiles)
            and db.execute("PRAGMA integrity_check").fetchone()==("ok",) and bool(panel.sources))
        panel.tray.hide()
        db.close()
        sys.exit(0 if ok else 2)
    if "--compact" not in sys.argv or not QSystemTrayIcon.isSystemTrayAvailable():
        panel.open_window()
    app.aboutToQuit.connect(panel.tray.hide)
    app.exec()
    db.close()
