import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import os
os.environ["QT_QPA_PLATFORM"]="offscreen"
from localguard import monitor as m
app=m.QApplication.instance() or m.QApplication([])


class MonitorTests(unittest.TestCase):
    def panel(self,db):
        p=m.Panel(db)
        p.timer.stop()
        self.addCleanup(p.deleteLater)
        self.addCleanup(p.notice.hide)
        self.addCleanup(p.overlay.hide)
        self.addCleanup(p.tray.hide)
        return p

    def test_theme_and_visibility(self):
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        p.paint_theme(1,"#008572")
        p.visibility.trigger()
        self.assertFalse(p.overlay.isVisible())
        p.visibility.trigger()
        self.assertTrue(p.visibility.isChecked())
        self.assertTrue(p.overlay.isVisible())
        self.assertEqual(db.execute("select dark,accent from appearance").fetchone(),(1,"#008572"))
        self.assertTrue(all(not image.pixmap().isNull() for image,_,_ in p.tiles))

    def setUp(self):
        for name in ("power", "headphones", "ethernet"):
            mock = patch.object(m.ports, name, return_value={})
            mock.start()
            self.addCleanup(mock.stop)

    def test_sequence(self):
        device = {"USB-example": ("测试设备", "USB")}
        with tempfile.TemporaryDirectory() as folder, patch.object(
            m, "scan", side_effect=[device, OSError("retry"), device, {}, {}, device]
        ):
            path = Path(folder) / "test.db"
            db = m.connect(path)
            panel = self.panel(db)
            panel.sound.setChecked(False)
            for _ in range(5):
                panel.poll()
            self.assertEqual(panel.history.rowCount(), 2)
            db.close()
            db = m.connect(path)
            self.assertEqual(db.execute("SELECT action FROM events ORDER BY rowid").fetchall(),
                             [("移除",), ("陌生接入",)])
            db.close()

    def test_ports(self):
        db = m.connect(":memory:")
        self.addCleanup(db.close)
        usb = {"USB1": ("Mouse", "USB")}
        hdmi = {"HDMI:1": ("TV", "HDMI")}
        with patch.object(m, "scan", side_effect=[{}, usb, usb, {}]), patch.object(
                m, "displays", side_effect=[{}, hdmi, OSError(), {}]):
            panel = self.panel(db)
            panel.sound.setChecked(False)
            panel.poll()
            panel.poll()
            self.assertEqual(len(panel.old), 2)
            panel.poll()
            self.assertEqual(db.execute("SELECT action,kind FROM events ORDER BY rowid").fetchall(),
                             [("陌生接入", "USB"), ("陌生接入", "HDMI"), ("移除", "USB"), ("移除", "HDMI")])

    @patch.object(m, "scan", return_value={})
    @patch.object(m, "displays", return_value={})
    def test_signal_retry(self, displays, scan):
        db = m.connect(":memory:")
        self.addCleanup(db.close)
        for name in ("ethernet", "headphones", "power"):
            getattr(m.ports, name).side_effect = [{}, {name: (name, name)}, OSError(), {}]
        panel = self.panel(db)
        panel.sound.setChecked(False)
        panel.poll()
        panel.poll()
        self.assertEqual(len(panel.old), 3)
        self.assertEqual(panel.history.rowCount(), 3)
        panel.poll()
        self.assertEqual(panel.history.rowCount(), 6)

    @patch.object(m.QMessageBox, "exec", return_value=m.QMessageBox.Yes)
    @patch.object(m, "displays", return_value={})
    def test_trust(self, displays, confirm):
        db = m.connect(":memory:")
        self.addCleanup(db.close)
        key = r"USB\VID_1234&PID_4567\ABC"
        device = {key: ("Keyboard", "USB")}
        with patch.object(m, "scan", side_effect=[{}, device, {}, device]):
            panel = self.panel(db)
            panel.sound.setChecked(False)
            panel.poll()
            self.assertEqual(panel.unknown, {key})
            panel.decision(key)
            panel.poll()
            panel.poll()
            self.assertFalse(panel.unknown)
            self.assertEqual(db.execute("select action from events order by rowid").fetchall(),
                             [("陌生接入",), ("移除",), ("接入",)])
            panel.set_trust(key,False)
            self.assertEqual(panel.unknown, {key})
            self.assertEqual(panel.trust_state("LAN:1"), "默认信任")

    @patch.object(m.QMessageBox, "exec", return_value=m.QMessageBox.Yes)
    @patch.object(m, "scan", return_value={})
    @patch.object(m, "displays", return_value={})
    def test_default_and_session(self, displays, scan, confirm):
        db = m.connect(":memory:")
        self.addCleanup(db.close)
        jack = {"JACK:1": ("耳机", "音频")}
        m.ports.headphones.side_effect = [jack, {}, jack]
        m.ports.power.return_value = {"POWER:AC": ("电源", "供电")}
        m.ports.ethernet.return_value = {"LAN:1": ("网口", "网络")}
        panel = self.panel(db)
        panel.sound.setChecked(False)
        self.assertEqual(panel.unknown, {"JACK:1"})
        panel.decision("JACK:1")
        self.assertEqual(panel.trust_state("JACK:1"), "本次信任")
        panel.poll()
        panel.poll()
        self.assertEqual(panel.unknown, {"JACK:1"})
        self.assertEqual(db.execute("SELECT * FROM trusted").fetchall(), [])

    def test_settings_round_trip(self):
        from localguard.settings_ui import Settings
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        d=Settings(p)
        d.theme.setCurrentIndex(1)
        d.set_color("ink","#eeeaff")
        d.set_color("accent","#008572")
        d.size.setValue(16)
        d.flags["visible"].setChecked(False)
        d.bar_size.setValue(13)
        d.sound.setChecked(False)
        d.accept()
        self.assertTrue(d.result())
        q=self.panel(db)
        self.assertEqual((q.dark,q.accent,q.ui["ink"],q.ui["size"]),(1,"#008572","#eeeaff",16))
        self.assertFalse(q.sound.isChecked())
        self.assertFalse(q.overlay.isVisible())
        self.assertEqual(q.overlay.opts["size"],13)
        cancel=Settings(q,1)
        cancel.load(True)
        cancel.reject()
        self.assertFalse(q.overlay.isVisible())
        self.assertEqual(q.dark,1)
        reset=Settings(q)
        reset.load(True)
        reset.accept()
        self.assertEqual(q.dark,0)
        self.assertTrue(q.overlay.isVisible())

    def test_live_positions(self):
        from localguard.settings_ui import Settings
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        snapshot=db.execute("select * from preferences").fetchall()
        original=p.overlay.opts.copy()
        d=Settings(p,1)
        positions={}
        for k,b in d.buttons.items():
            b.click()
            positions[k]=(p.overlay.x(),p.overlay.y())
            if k in ("bl","br"):
                area=app.primaryScreen().availableGeometry()
                self.assertEqual(area.bottom()-p.overlay.geometry().bottom(),2)
        self.assertEqual(len(set(positions.values())),6)
        self.assertLess(positions["tl"][1],positions["ml"][1])
        self.assertLess(positions["ml"][1],positions["bl"][1])
        self.assertLess(positions["tl"][0],positions["tr"][0])
        d.flags["visible"].click()
        self.assertFalse(p.overlay.isVisible())
        d.theme.setCurrentIndex(1)
        d.preview_theme()
        self.assertTrue(p.dark)
        d.reject()
        self.assertEqual(p.overlay.opts,original)
        self.assertFalse(p.dark)
        self.assertEqual(snapshot,db.execute("select * from preferences").fetchall())
        d=Settings(p,1)
        d.buttons["mr"].click()
        d.accept()
        self.assertEqual(self.panel(db).overlay.opts["anchor"],"mr")

    @patch.object(m, "displays", return_value={})
    @patch.object(m, "scan", return_value={})
    def test_notice_queue(self,scan,displays):
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        p.sound.setChecked(False)
        a,b=r"USB\VID_1111\A",r"USB\VID_2222\B"
        scan.return_value={a:("First","USB"),b:("Second","USB")}
        p.poll()
        n=p.notice
        self.assertEqual(n.current,a)
        self.assertEqual(len(n.queue),2)
        self.assertTrue(n.windowFlags() & m.Qt.WindowDoesNotAcceptFocus)
        n.session.click()
        self.assertEqual(p.trust_state(a),"本次信任")
        self.assertEqual(n.current,b)
        n.block.click()
        self.assertFalse(n.isVisible())
        self.assertEqual(p.trust_state(b),"黑名单")
        scan.return_value={}
        p.poll()
        scan.return_value={b:("Second","USB")}
        p.poll()
        self.assertIn("黑名单",n.heading.text())
        self.assertFalse(n.always.isVisible())
        scan.return_value={}
        p.poll()
        self.assertIsNone(n.current)
        p.ui["quiet"]=True
        scan.return_value={a:("First","USB")}
        p.poll()
        self.assertFalse(n.isVisible())
        self.assertIn(a,p.unknown)
        p.ui["quiet"]=False
        p.poll()
        self.assertIsNone(n.current)
        scan.return_value={}
        p.poll()
        scan.return_value={a:("First","USB")}
        p.poll()
        n.always.click()
        self.assertEqual(p.trust_state(a),"已信任")

    @patch.object(m, "displays", return_value={})
    @patch.object(m, "scan", return_value={})
    def test_notice_dismiss(self,scan,displays):
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        p.sound.setChecked(False)
        p.ui["notice_seconds"]=0
        m.ports.headphones.return_value={"JACK:1":("Headset","耳机")}
        p.poll()
        n=p.notice
        self.assertTrue(n.isVisible())
        self.assertFalse(n.timer.isActive())
        self.assertFalse(n.always.isVisible())
        n.close_btn.click()
        p.poll()
        self.assertFalse(n.isVisible())
        self.assertIn("JACK:1",p.unknown)


    @patch.object(m,"displays",return_value={})
    @patch.object(m,"scan")
    def test_blacklist_button(self,scan,displays):
        from PySide6.QtWidgets import QPushButton
        key=r"USB\VID_1234\X"
        scan.return_value={key:("Keyboard","USB")}
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        def buttons():
            return {b.text():b for b in p.live.cellWidget(0,5).findChildren(QPushButton)}
        self.assertIn("加入黑名单",buttons())
        p.set_trust(key,True)
        with patch.object(m.QMessageBox,"exec",side_effect=[m.QMessageBox.No,m.QMessageBox.Yes,m.QMessageBox.Yes]):
            buttons()["加入黑名单"].click()
            self.assertEqual(p.trust_state(key),"已信任")
            buttons()["加入黑名单"].click()
            self.assertEqual(p.trust_state(key),"黑名单")
            buttons()["移出黑名单"].click()
            self.assertEqual(p.trust_state(key),"陌生")


    @patch.object(m,"displays",return_value={})
    @patch.object(m,"scan")
    @patch.object(m.dc,"DiskTask")
    @patch.object(m.QMessageBox,"warning")
    @patch.object(m.QMessageBox,"exec",return_value=m.QMessageBox.Yes)
    def test_disk_restriction(self,confirm,warning,task,scan,displays):
        from PySide6.QtWidgets import QPushButton
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        key=r"USB\VID_1234&PID_0011\X"
        disk={key:("Test Disk","USB · USB · 类型=存储设备 · 厂商=Test")}
        scan.return_value=disk
        p=self.panel(db)
        p.sound.setChecked(False)
        p.set_trust(key,True,"黑名单")
        self.assertFalse(task.called)
        buttons={b.text():b for b in p.live.cellWidget(0,5).findChildren(QPushButton)}
        buttons["禁止访问"].click()
        task.assert_called_once_with(key,False,p)
        p.disk_result(key,False,7)
        self.assertEqual(p.disk_status[key],"未确认")
        p.poll()
        self.assertEqual(task.call_count,1)
        scan.return_value={}
        p.poll()
        scan.return_value=disk
        p.poll()
        self.assertEqual(task.call_count,2)
        p.disk_result(key,False,0)
        self.assertEqual(p.disk_status[key],"已禁用")
        p.set_trust(key,False)
        self.assertEqual(p.trust_state(key),"黑名单")
        p.disk_action(key)
        task.assert_called_with(key,True,p)
        p.disk_result(key,True,10)
        self.assertNotIn(key,p.restricted)
        self.assertEqual(p.trust_state(key),"黑名单")

    @patch.object(m,"displays",return_value={})
    @patch.object(m,"scan",return_value={})
    @patch.object(m.dc,"DiskTask")
    @patch.object(m.QMessageBox,"information")
    @patch.object(m.QMessageBox,"exec",return_value=m.QMessageBox.Yes)
    def test_offline_disk_policy(self,confirm,notice,task,scan,displays):
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        key=r"USB\VID_17EF&PID_38AF\TEST"
        disk={key:("Test","USB · USB · 类型=存储设备 · 厂商=LX")}
        scan.return_value=disk
        p.poll()
        p.set_trust(key,True,"黑名单")
        scan.return_value={}
        p.poll()
        def select(win):
            from PySide6.QtWidgets import QPushButton
            next(b for b in win.findChildren(QPushButton) if b.text()=="禁止访问").click()
        with patch.object(m.QDialog,"exec",select):
            p.list_trusted()
        self.assertIn(key,p.restricted)
        self.assertFalse(task.called)
        scan.return_value=disk
        p.poll()
        task.assert_called_once_with(key,False,p)

    @patch.object(m,"displays",return_value={})
    @patch.object(m,"scan",return_value={})
    @patch.object(m.dc,"DiskTask")
    def test_usb_popup_policy(self,task,scan,displays):
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        p=self.panel(db)
        key=r"USB\VID_17EF&PID_38AF\TEST"
        scan.return_value={key:("Test","USB · USB · 类型=存储设备 · 厂商=LX")}
        p.poll()
        def select(box):
            m.QTimer.singleShot(0,box.button(m.QMessageBox.Yes).click)
            return m.QDialog.exec(box)
        with patch.object(m.QMessageBox,"exec",select):
            p.notice.block.click()
        self.assertIn(key,p.restricted)
        task.assert_called_once_with(key,False,p)
        p.hide()

    def test_disk_guard(self):
        key=r"USB\VID_1234&PID_0011\X"
        self.assertFalse(m.dc.eligible(key,("Input","USB · 类型=鼠标")))
        self.assertFalse(m.dc.eligible(key,("Combo","USB · 类型=键盘 / 存储设备")))
        self.assertFalse(m.dc.eligible("POWER:AC",("Test","USB · 类型=存储设备")))
        with self.assertRaises(ValueError):
            m.dc.command(key+"';",False)


class RuntimeTests(unittest.TestCase):
    def test_second_process_activates_first(self):
        import subprocess,sys,uuid
        from unittest.mock import Mock
        name="LocalGuard-test-"+uuid.uuid4().hex
        server=m.instance_server(app,name)
        self.addCleanup(server.lock.unlock)
        self.addCleanup(server.close)
        target=Mock()
        m.handle_activation(server,target)
        subprocess.run([sys.executable,"-c",
            f"from PySide6.QtCore import QCoreApplication;from localguard.runtime_service import instance_server;a=QCoreApplication([]);assert instance_server(a,'{name}') is None"],
            check=True,timeout=10)
        from PySide6.QtTest import QTest
        QTest.qWait(150)
        target.open_window.assert_called_once()

    def test_worker_event_burst(self):
        import threading
        from PySide6.QtTest import QTest
        main=threading.get_ident()
        seen=[]
        def read():
            return threading.get_ident()
        svc=m.Scanner(app,[("test",read)],lambda data,errors:seen.append((threading.get_ident(),data["test"])))
        self.addCleanup(svc.stop)
        for i in range(20):
            svc.notify()
        from PySide6.QtCore import QEventLoop,QTimer
        loop=QEventLoop()
        QTimer.singleShot(500,loop.quit)
        loop.exec()
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0][0],main)
        self.assertNotEqual(seen[0][1],main)


    def test_rules_search_and_pagination(self):
        key=r"USB\VID_0011\A"
        device={key:("Sample","USB")}
        db=m.connect(":memory:")
        self.addCleanup(db.close)
        with patch.object(m,"scan",return_value=device) as scan, patch.object(m,"displays",return_value={}):
            p=m.Panel(db)
            self.addCleanup(p.overlay.hide)
            self.addCleanup(p.tray.hide)
            self.addCleanup(p.deleteLater)
            p.timer.stop()
            p.sound.setChecked(False)
            p.set_trust(key,True,"1 小时")
            self.assertEqual(p.trust_state(key),"限时信任")
            with patch("localguard.monitor.time.time",return_value=p.rules[key][1]+1):
                p.poll()
            self.assertIn(key,p.unknown)
            p.set_trust(key,True,"黑名单")
            scan.return_value={}
            p.poll()
            scan.return_value=device
            p.poll()
            self.assertEqual(p.logs[0][1],"黑名单接入")
            p.filter.setCurrentText("规则日志")
            self.assertEqual(p.logs[0][1],"黑名单")
            p.filter.setCurrentIndex(0)
            db.executemany("INSERT INTO events VALUES (?,?,?,?,?)",[("2026","接入","Test","USB",key)]*51)
            p.search.setText("test")
            self.assertEqual(len(p.logs),50)
            p.turn(1)
            self.assertEqual(len(p.logs),1)

class DeviceInfoTests(unittest.TestCase):
    def test_no_vendor(self):
        from localguard.usb_devices import describe
        self.assertEqual(describe("耳机口 · 音频端点"),("未知","耳机"))
        self.assertEqual(describe("USB · HIDClass · 类型=鼠标 · 厂商=Instant"),("Instant","鼠标"))

    def test_hid_and_storage(self):
        from localguard import usb_devices as u
        with patch.object(u.cm,"CM_Get_Child",return_value=1):
            self.assertEqual(u.device_type(1,"HIDClass","USB\\Class_03&SubClass_01&Prot_02"),"鼠标")
            self.assertEqual(u.device_type(1,"HIDClass","USB\\Class_03&SubClass_01&Prot_01"),"键盘")
            self.assertEqual(u.device_type(1,"USB","USB\\Class_08&SubClass_06"),"存储设备")
            self.assertEqual(u.device_type(1,"USB","USB\\Class_FF&SubClass_01"),"USB 设备")

class FileAuditTests(unittest.TestCase):
    def test_real_directory_notifications(self):
        from localguard import storage_log as s
        import time
        with tempfile.TemporaryDirectory() as folder:
            watch=s.Watch(folder)
            try:
                path=Path(folder)/"测试.txt"
                path.write_text("test")
                path.rename(path.with_suffix(".log")).unlink()
                changes=[]
                for _ in range(40):
                    time.sleep(.025)
                    changes.extend(watch.read())
                    if (2,"测试.log") in changes:
                        break
                rows=list(s.file_rows("E:/",changes))
                for action in ("创建","内容或属性变更","重命名","删除"):
                    self.assertIn(action,[r[0] for r in rows])
                self.assertIn(("重命名","E:/测试.txt","E:/测试.log"),rows)
            finally:
                watch.close()

    def test_security_scope(self):
        from localguard import storage_log as s
        xml=r"""<Event><System><EventID>4663</EventID><TimeCreated SystemTime="2026-01-01T12:34:56.000Z"/></System>
        <EventData><Data Name="ObjectType">File</Data><Data Name="ObjectName">E:\test.txt</Data>
        <Data Name="ProcessName">reader.exe</Data><Data Name="AccessMask">0x1</Data></EventData></Event>"""
        self.assertIsNone(s.security_row(xml,{}))
        row=s.security_row(xml,{"E:\\"})
        self.assertIn("读取",row[-1])
        self.assertIn("reader.exe",row[-1])
        self.assertEqual(s.security_row(xml.replace("4663","4656"),{"E:\\"})[2],"拒绝访问")

    @patch.object(m,"scan",return_value={})
    @patch.object(m,"displays",return_value={})
    def test_storage_search_and_export(self,*_):
        import csv
        db=m.connect(":memory:")
        p=m.Panel(db)
        p.timer.stop()
        self.addCleanup(db.close)
        self.addCleanup(p.tray.hide)
        self.addCleanup(p.overlay.hide)
        self.addCleanup(p.notice.hide)
        p.store_batch([("2026","重命名","E:/a","E:/b","E:/","Drive","ABCD","")],"测试")
        p.filter.setCurrentText("存储日志")
        p.search.setText("E:/b")
        self.assertEqual(len(p.logs),1)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"events.csv"
            with patch.object(m.QFileDialog,"getSaveFileName",return_value=(str(path),"")):
                p.export()
            with path.open(encoding="utf-8-sig") as f:
                self.assertEqual(list(csv.reader(f))[1][3],"E:/b")
    def test_storage_worker_flush(self):
        from localguard import storage_log as s
        from PySide6.QtCore import QObject
        class Receiver(QObject):
            def __init__(self):
                super().__init__()
                self.db=m.connect(":memory:")
                self.rows=[]
            def store_batch(self,rows,state):
                self.rows.extend(rows)
        receiver=Receiver()
        with tempfile.TemporaryDirectory() as tmp, patch.object(s,"volumes",return_value={tmp+os.sep:("USB","123")}):
            worker=s.StorageMonitor(receiver)
            worker.batch.connect(receiver.store_batch)
            worker.start()
            try:
                for i in range(50):
                    app.processEvents()
                    if receiver.rows:
                        break
                    s.time.sleep(.02)
                self.assertEqual(receiver.rows[0][1],"开始监听")
                (Path(tmp)/"file.txt").write_text("hello")
            finally:
                worker.stop()
            self.assertIn("创建",[r[1] for r in receiver.rows])
            self.assertEqual(receiver.rows[-1][1],"停止监听")
        receiver.db.close()

class ProfileTests(unittest.TestCase):
    def setUp(self):
        from localguard.device_info import USBScan
        self.db=m.connect(":memory:")
        self.addCleanup(self.db.close)
        self.usb=USBScan()
        self.key=r"USB\VID_1234&PID_5678\sample"
        self.usb[self.key]=("Mouse","USB")
        self.usb.metadata[self.key]={"parents":[("root","Hub","USB")]}
        with patch.object(m,"collect",return_value=({"USB":{}},[])):
            self.panel=MonitorTests.panel(self,self.db)
        self.panel.sound.setChecked(False)
        self.panel.receive({"USB":self.usb},[])

    def test_notes(self):
        from PySide6.QtWidgets import QLineEdit,QPushButton
        def save(win):
            for entry,value in zip(win.findChildren(QLineEdit),["Desk","Alice","Work"]):
                entry.setText(value)
            next(b for b in win.findChildren(QPushButton) if b.objectName()=="primary").click()
        state=self.panel.trust_state(self.key)
        with patch.object(m.profiles.QDialog,"exec",save):
            m.profiles.edit(self.panel,self.key)
        self.panel.receive({"USB":{}},[])
        self.panel.receive({"USB":self.usb},[])
        m.profiles.initialize(self.panel)
        self.assertEqual(self.panel.aliases[self.key],"Desk")
        self.assertEqual(self.panel.trust_state(self.key),state)
        self.assertEqual(self.db.execute("select owner,note from profiles").fetchone(),("Alice","Work"))
        self.assertEqual(self.db.execute("select count(*) from events").fetchone(),(3,))

    def test_tree(self):
        def inspect(win):
            tree=win.findChild(m.profiles.QTabWidget).widget(1)
            root=tree.topLevelItem(0)
            self.assertEqual(root.text(0),"Hub")
            self.assertEqual(root.child(0).text(0),"Mouse")
        with patch.object(m.profiles.QDialog,"exec",inspect):
            self.panel.profiles()

class SafeRemovalTests(unittest.TestCase):
    def test_cross_thread_release_and_cancelled_eject(self):
        from localguard import storage_log as s
        with tempfile.TemporaryDirectory() as folder:
            watch=s.Watch(folder)
            try:
                (Path(folder)/"last.txt").write_text("last")
                self.assertEqual(s.we.WaitForSingleObject(watch.ov.hEvent,2000),0)
                t=s.threading.Thread(target=watch.callback,args=(None,None,s.QUERY_REMOVE,None,0))
                t.start()
                t.join(2)
                self.assertFalse(t.is_alive())
                self.assertIsNone(watch.handle)
                self.assertIn((1,"last.txt"),list(watch.read()))
                self.assertEqual(watch.read(),[])
                self.assertTrue(s.info_api.deferred(folder))
                with patch.object(s.info_api,"disk_paths") as probe:
                    self.assertEqual(s.info_api.volume_details(["test"]),[])
                    probe.assert_not_called()
                watch.callback(None,None,s.QUERY_FAILED,None,0)
                self.assertFalse(s.info_api.deferred(folder))
            finally:
                watch.close()
                watch.close()
                s.info_api.defer_probes(folder,0)

    def test_pending_read_cancelled_from_another_thread(self):
        from localguard import storage_log as s
        with tempfile.TemporaryDirectory() as folder:
            watch=s.Watch(folder)
            try:
                t=s.threading.Thread(target=watch.callback,args=(None,None,s.REMOVE_PENDING,None,0))
                t.start()
                t.join(2)
                self.assertFalse(t.is_alive())
                self.assertIsNone(watch.handle)
                self.assertTrue(watch.removing)
            finally:
                watch.close()
                s.info_api.defer_probes(folder,0)

    def test_no_watch_if_notification_fails(self):
        from localguard import storage_log as s
        with tempfile.TemporaryDirectory() as folder, patch.object(s.info_api.cm,"CM_Register_Notification",return_value=1):
            with self.assertRaises(OSError):
                s.Watch(folder)
