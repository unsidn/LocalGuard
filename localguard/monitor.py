import ctypes as c
import sqlite3
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QApplication,QDialog,QFileDialog,QMessageBox,QVBoxLayout,QSystemTrayIcon,QComboBox)
import csv
from localguard import disk_control as dc
from localguard import profiles
import time
import sys
from localguard.dashboard import Dashboard, table, button
from localguard import ports
from localguard.display_ports import displays

from localguard.usb_devices import scan
from localguard.runtime_service import Scanner, collect, instance_server, handle_activation
from localguard.storage import connect
from localguard.storage_log import StorageMonitor
from localguard.notifications import DeviceNotice

def changes(old, new, now):
    if old is None:
        return []
    return [(now, action, *src[key], key)
            for action, src, other in [("移除", old, new), ("接入", new, old)]
            for key in sorted(src.keys() - other.keys())]


class Panel(Dashboard):
    def __init__(self,db,background=False):
        super().__init__()
        self.setObjectName("main")
        self.db=db
        self.trusted={r[0] for r in db.execute("SELECT device FROM trusted")}
        self.rules={k:(mode,expiry) for k,mode,expiry in db.execute("SELECT device,mode,expires FROM rules")}
        self.old={}
        self.sources={}
        self.pending={}
        self.failed=[]
        self.session_trust=set()
        self.restricted=dict(db.execute("SELECT device,name FROM disk_policy"))
        self.disk_status={}
        self.tasks={}
        self.attempted=set()
        profiles.initialize(self)
        self.build()
        if background:
            QApplication.instance().aboutToQuit.connect(self.wait_disks)
        self.notice=DeviceNotice(self)
        self.storage_monitor=None
        self.log_dirty=False
        if background:
            self.storage_monitor=StorageMonitor(self)
            self.storage_monitor.batch.connect(self.store_batch)
            self.storage_monitor.finished.connect(lambda:self.coverage.setText("文件监控已停止"))
            QApplication.instance().aboutToQuit.connect(self.storage_monitor.stop)
            self.storage_monitor.start()
        self.readers=(("USB",scan),("显示接口",displays),("供电",ports.power),
                      ("网口",ports.ethernet),("耳机",ports.headphones))
        self.scanner=Scanner(QApplication.instance(),self.readers,self.receive) if background else None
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
        if key in self.rules:
            return self.rules[key][0]
        if key in self.session_trust:
            return "本次信任"
        if not self.identifiable(key):
            return "本次信任" if key in self.session_trust else "陌生"
        return "已信任" if key in self.trusted else "陌生"


    def store_batch(self,rows,state):
        self.coverage.setText(state)
        if rows:
            try:
                with self.db:
                    self.db.executemany("INSERT INTO file_events VALUES(?,?,?,?,?,?,?,?)",rows)
                self.log_dirty=True
            except sqlite3.Error as exc:
                self.coverage.setText("文件日志写入失败")
                self.coverage.setToolTip(str(exc))

    def wait_disks(self):
        for task in list(self.tasks.values()):
            task.wait()

    def disk_info(self,key):
        if key in self.old:
            return self.old[key]
        return self.db.execute("SELECT name,kind FROM events WHERE device=? ORDER BY rowid DESC LIMIT 1",(key,)).fetchone()

    def disk_action(self,key,choose=False):
        if key in self.tasks:
            return
        info=self.disk_info(key)
        restore=key in self.restricted
        online=key in self.pending.get("USB",{})
        if not info or (not restore and not dc.eligible(key,info)):
            QMessageBox.warning(self,"不能禁用","无法确认该设备是独立 USB 存储磁盘。")
            return
        if key in self.old and not online:
            QMessageBox.warning(self,"设备状态未知","请等待 USB 扫描恢复后重试。")
            return
        if restore and not online:
            QMessageBox.warning(self,"设备未连接","请接回原设备以恢复磁盘。")
            return
        box=QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setWindowTitle("恢复访问" if restore else "USB 存储访问策略")
        prompt=("重新启用此磁盘并移除禁止访问规则？恢复后仍保留黑名单告警。" if restore else
                ("请先保存文件并停止读写。禁止访问将尝试立即禁用此磁盘。" if online else
                 "设备已拔出。禁止访问规则将在下次检测到该设备时尝试执行。")+
                "禁用影响本机所有用户，退出后仍可能保持禁用。执行时需要管理员授权。")
        box.setText("\n".join([info[0],key,"",prompt]))
        box.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        box.button(QMessageBox.Yes).setText("恢复访问" if restore else
            ("加入并禁止访问" if choose else "禁止访问") if online else "下次接入时禁用")
        box.button(QMessageBox.No).setText("取消")
        alert=box.addButton("仅告警",QMessageBox.ActionRole) if choose else None
        box.setDefaultButton(QMessageBox.No)
        answer=box.exec()
        if key in self.tasks or restore!=(key in self.restricted):
            return
        if online and (self.old.get(key) is not info or key not in self.pending.get("USB",{})):
            QMessageBox.warning(self,"连接变化","设备连接发生变化，请重新确认。")
            return
        if alert is not None and box.clickedButton()==alert:
            self.set_trust(key,True,"黑名单")
            return
        if answer!=QMessageBox.Yes:
            return
        if not restore:
            if self.trust_state(key)!="黑名单":
                self.set_trust(key,True,"黑名单")
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO disk_policy VALUES (?,?)",(key,info[0]))
                self.db.execute("INSERT INTO audit VALUES(datetime('now','localtime'),?,?,?)",("设置禁止访问",info[0],key))
            self.restricted[key]=info[0]
            if self.filter.currentText()=="规则日志":
                self.refresh()
        if online:
            self.start_disk(key,restore)
        else:
            self.render_live()
            QMessageBox.information(self,"禁止访问规则已保存","下次接入时请确认 Windows 管理员授权。当前设备未被禁用。")

    def start_disk(self,key,restore=False):
        if key in self.tasks or key not in self.restricted or key not in self.pending.get("USB",{}):
            return
        if not restore and not dc.eligible(key,self.pending["USB"][key]):
            return
        self.attempted.add(key)
        task=dc.DiskTask(key,restore,self)
        self.tasks[key]=task
        self.disk_status[key]="恢复中" if restore else "禁用中"
        task.result.connect(self.disk_result)
        task.finished.connect(task.deleteLater)
        if self.storage_monitor and not restore:
            self.storage_monitor.released.clear()
            self.storage_monitor.pause.set()
            self.storage_monitor.wake.set()
            task.storage=self.storage_monitor
        task.start()
        self.render_live()

    def disk_result(self,key,restore,code):
        self.tasks.pop(key,None)
        if self.storage_monitor and not self.tasks:
            self.storage_monitor.pause.clear()
            self.storage_monitor.wake.set()
        name=self.restricted[key]
        success=code==(10 if restore else 0)
        reason=dc.RESULT.get(code,"Windows 返回 "+str(code))
        if not success and code in (0,10):
            reason="设备状态未知"
        with self.db:
            if success and restore:
                self.db.execute("DELETE FROM disk_policy WHERE device=?",(key,))
                self.restricted.pop(key)
                self.disk_status.pop(key,None)
            else:
                self.disk_status[key]="已禁用" if success else "未确认"
            self.db.execute("INSERT INTO audit VALUES(datetime('now','localtime'),?,?,?)",
                            (("恢复：" if restore else "禁止：")+reason,name,key))
        self.render_live()
        self.refresh()
        if not success:
            QMessageBox.warning(self,"未确认磁盘状态",name+"\n"+reason+"\n规则已保留。请在信任与黑名单中重试或恢复。")
        else:
            self.tray.showMessage("LocalGuard · "+reason,name)

    def enforce(self):
        present=self.pending.get("USB")
        if present is None:
            return
        self.attempted.intersection_update(present)
        for key in list(self.disk_status):
            if key not in present and key not in self.tasks:
                self.disk_status.pop(key)
        for key in self.restricted.keys() & present.keys():
            if key not in self.attempted and dc.eligible(key,present[key]):
                self.start_disk(key)

    def confirm_blacklist(self,key):
        info=self.old.get(key)
        if not info or not self.identifiable(key):
            return
        state=self.trust_state(key)
        if state in ("默认信任","黑名单"):
            return
        box=QMessageBox(self)
        if dc.eligible(key,info):
            self.disk_action(key,choose=True)
            return
        box.setWindowTitle("加入黑名单")
        box.setTextFormat(Qt.PlainText)
        box.setText("\n".join([*info,key,"",f"当前状态为「{state}」。确认替换为黑名单规则？",
                               "再次接入时将重点告警，不会禁用设备。"]))
        box.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec()==QMessageBox.Yes and self.old.get(key) is info and self.trust_state(key)==state:
            self.set_trust(key,True,"黑名单")

    def decision(self,key):
        info=self.old.get(key)
        if not info:
            return
        approve=self.trust_state(key)=="陌生"
        persistent=self.identifiable(key)
        detail="撤销此设备的当前规则？"
        if approve:
            detail=("选择处理方式。同型号设备可能共用标识。" if persistent else
                    "无法确认设备身份。仅信任本次连接？检测到断开或退出后失效。")
        box=QMessageBox(self)
        box.setWindowTitle("确认信任" if approve else "撤销信任")
        box.setTextFormat(Qt.PlainText)
        box.setText("\n".join([*info,key,"",detail]))
        choice=QComboBox()
        if approve:
            choice.addItems(["永久信任","本次信任","1 小时","24 小时","黑名单"] if persistent else ["本次信任"])
            if persistent:
                box.setText(box.text()+"\n黑名单只告警，不拦截。")
                box.layout().addWidget(choice,box.layout().rowCount(),0,1,box.layout().columnCount())
        box.setStandardButtons(QMessageBox.Yes|QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec()!=QMessageBox.Yes or self.old.get(key) is not info:
            return
        if choice.currentText()=="黑名单" and dc.eligible(key,info):
            self.disk_action(key,choose=True)
            return
        self.set_trust(key,approve,choice.currentText())

    def set_trust(self,key,approve,mode="永久信任"):
        if key in self.restricted or key.startswith(("POWER:","LAN:")):
            return
        if approve and not self.identifiable(key):
            mode="本次信任"
        if not approve:
            mode="撤销规则"
        record=self.db.execute("SELECT name FROM trusted WHERE device=? UNION SELECT name FROM rules WHERE device=?",(key,key)).fetchone()
        name=self.old.get(key,record or (key,))[0]
        expiry=None
        if mode in ("1 小时","24 小时"):
            expiry=int(time.time())+3600*int(mode.split()[0])
        with self.db:
            for table_name in ("trusted","rules"):
                self.db.execute(f"DELETE FROM {table_name} WHERE device=?",(key,))
            if mode=="永久信任":
                self.db.execute("INSERT INTO trusted VALUES (?,?,datetime('now','localtime'))",(key,name))
            elif expiry or mode=="黑名单":
                self.db.execute("INSERT INTO rules VALUES (?,?,?,?)",(key,name,"限时信任" if expiry else mode,expiry))
            self.db.execute("INSERT INTO audit VALUES(datetime('now','localtime'),?,?,?)",(mode,name,key))
        self.trusted.discard(key)
        self.session_trust.discard(key)
        self.rules.pop(key,None)
        if mode=="永久信任":
            self.trusted.add(key)
        elif mode=="本次信任":
            self.session_trust.add(key)
        elif expiry or mode=="黑名单":
            self.rules[key]=("限时信任" if expiry else mode,expiry)
        self.render_live()
        if key==self.notice.current:
            self.notice.dismiss()
        else:
            self.notice.sync()
        if self.filter.currentText()=="规则日志":
            self.refresh()
        self.update_stats()

    def expire(self):
        expired=[k for k,(_,end) in self.rules.items() if end and end<=time.time()]
        for key in expired:
            self.set_trust(key,False)
        return expired

    def list_trusted(self):
        win=QDialog(self)
        win.setWindowTitle("信任与黑名单")
        win.resize(960,410)
        layout=QVBoxLayout(win)
        t=table(["设备","规则 / 到期时间","实例 ID","操作"],[180,165,0,230])
        layout.addWidget(t)
        def reload():
            records=self.db.execute("SELECT device,name,'永久信任' FROM trusted ORDER BY added DESC").fetchall()
            records.extend((k,name,datetime.fromtimestamp(end).strftime("%Y-%m-%d %H:%M") if end else mode)
                           for k,name,mode,end in self.db.execute("SELECT * FROM rules"))
            records.extend((k,self.old[k][0],"仅本次连接") for k in self.session_trust)
            t.setRowCount(0)
            t.setRowCount(len(records))
            for r,(key,name,added) in enumerate(records):
                for c,text in enumerate((name,added,key)):
                    self.cell(t,r,c,text)
                if key in self.restricted:
                    self.cell(t,r,1,"禁止访问 · "+self.disk_status.get(key,"待核实" if key in self.old else "离线"))
                    self.inline(t,r,3,button("恢复访问",lambda checked=False,k=key:manage(k),"link"))
                    if key not in self.old and key not in self.tasks:
                        t.cellWidget(r,3).layout().insertWidget(1,button("取消禁用",lambda checked=False,k=key:cancel(k),"link"))
                    elif key not in self.tasks:
                        t.cellWidget(r,3).layout().insertWidget(1,button("重试禁用",lambda checked=False,k=key:retry(k),"link"))
                else:
                    self.inline(t,r,3,button("撤销规则",lambda checked=False,k=key:revoke(k),"link"))
                    if added=="黑名单" and dc.eligible(key,self.disk_info(key)):
                        self.cell(t,r,1,"黑名单 · 仅告警")
                        t.cellWidget(r,3).layout().insertWidget(1,button("禁止访问",lambda checked=False,k=key:manage(k),"link"))
        def cancel(key):
            if key in self.tasks or key in self.old:
                reload()
                return
            if QMessageBox.question(win,"取消下次禁用","仅取消自动禁用，保留告警。已禁用的磁盘需在设备管理器中恢复。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
            if key in self.old or key in self.tasks:
                reload()
                return
            with self.db:
                self.db.execute("DELETE FROM disk_policy WHERE device=?",(key,))
                self.db.execute("INSERT INTO audit VALUES(datetime('now','localtime'),?,?,?)",("取消自动禁用",self.restricted[key],key))
            self.restricted.pop(key)
            reload()
        def manage(key):
            win.accept()
            self.disk_action(key)
        def retry(key):
            if not dc.eligible(key,self.pending.get("USB",{}).get(key)):
                QMessageBox.warning(win,"无法重试","请先连接可识别的 USB 存储设备。")
                return
            win.accept()
            self.start_disk(key)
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
        if self.scanner:
            self.scanner.request()
        else:
            self.receive(*collect(self.readers))

    def receive(self,pending,failed):
        try:
            expired=self.expire()
            new={}
            for label in failed:
                new.update(self.sources.get(label,{}))
            for data in pending.values():
                new.update(data)
            self.update_tiles(pending)
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            profiles.observe(self,pending,now)
            rows = [row for label, data in pending.items()
                    for row in changes(self.sources.get(label), data, now)]
            rows = [(ts, {"陌生":"陌生接入","黑名单":"黑名单接入"}.get(self.trust_state(key),action) if action=="接入" else action,
                     name, kind, key) for ts, action, name, kind, key in rows]
            if rows:
                with self.db:
                    self.db.executemany("INSERT INTO events VALUES (?,?,?,?,?)", rows)
                self.refresh()
                if self.sound.isChecked() and not self.ui["quiet"]:
                    QApplication.beep()
            self.failed=failed
            self.pending=pending
            added=set()
            if new!=self.old:
                previous=self.unknown
                self.session_trust.intersection_update(new)
                self.old=new
                self.render_live()
                added=self.unknown-previous
            if self.storage_monitor and rows:
                self.storage_monitor.wake.set()
            if self.log_dirty and self.filter.currentText()=="存储日志" and self.page==0:
                self.refresh()
                self.log_dirty=False
            self.enforce()
            self.notice.sync(added-self.restricted.keys(),expired)
            self.sources.update(pending)
            self.update_stats()
        except (OSError, sqlite3.Error) as exc:
            self.failed=[str(exc)]
            self.status_style()
            self.overlay.setText("监控异常 · 正在重试")

    def backup(self):
        path,_=QFileDialog.getSaveFileName(self,"备份全部记录和设置","LocalGuard-backup.db","SQLite (*.db)")
        if not path:
            return
        try:
            with open(path,"xb"):
                pass
            dest=sqlite3.connect(path)
            try:
                self.db.backup(dest)
            finally:
                dest.close()
            QMessageBox.information(self,"备份完成","已保存记录、规则和设置。请妥善保管。")
        except FileExistsError:
            QMessageBox.warning(self,"备份未写入","请选择新的文件名，避免覆盖现有数据库。")
        except (OSError,sqlite3.Error) as exc:
            QMessageBox.warning(self,"备份失败",str(exc))

    def export(self):
        group=self.filter.currentText()
        headers,source={
            "存储日志":(["时间","操作","路径","新路径","盘符","卷标","卷序列号","详情"],"file_events"),
            "规则日志":(["时间","规则操作","设备名称","设备实例 ID"],"audit")
        }.get(group,(["时间","事件","设备名称","接口 / 类别","设备实例 ID"],"events"))
        path,_=QFileDialog.getSaveFileName(self,"导出该类全部记录",f"LocalGuard-{source}.csv","CSV (*.csv)")
        if not path:
            return
        try:
            with open(path,"w",encoding="utf-8-sig",newline="") as out:
                writer=csv.writer(out)
                writer.writerow(headers)
                for row in self.db.execute(f"SELECT * FROM {source} ORDER BY rowid DESC"):
                    writer.writerow(["'"+s if s.lstrip().startswith(("=","+","-","@")) else s for s in row])
        except (OSError,sqlite3.Error) as exc:
            QMessageBox.warning(self,"导出失败",str(exc))


def main():
    from PySide6.QtGui import QIcon
    c.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LocalGuard.Desktop.Monitor")
    import os
    testing="--self-test" in sys.argv
    if testing:
        os.environ["QT_QPA_PLATFORM"]="offscreen"
    app=QApplication(sys.argv)
    app.setApplicationName("LocalGuard")
    app.setApplicationVersion("1.2.0-beta")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[1]/"assets"/"LocalGuard.ico")))
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    if not testing:
        try:
            server=instance_server(app)
        except OSError as exc:
            QMessageBox.warning(None,"LocalGuard",str(exc))
            sys.exit(1)
        if server is None:
            sys.exit(0)
    if testing:
        db=connect(":memory:")
    elif getattr(sys,"frozen",False):
        folder=Path(os.environ["LOCALAPPDATA"])/"LocalGuard"
        folder.mkdir(parents=True,exist_ok=True)
        db=connect(folder/"events.db")
    else:
        db=connect(Path(__file__).resolve().parents[1]/"events.db")
    panel=Panel(db,background=not testing)
    if testing:
        from localguard.settings_ui import Settings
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
    handle_activation(server,panel)
    if "--compact" not in sys.argv or not QSystemTrayIcon.isSystemTrayAvailable():
        panel.open_window()
    app.aboutToQuit.connect(panel.tray.hide)
    app.exec()
    db.close()
