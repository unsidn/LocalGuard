import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import os
os.environ["QT_QPA_PLATFORM"]="offscreen"
import monitor as m
app=m.QApplication.instance() or m.QApplication([])


class MonitorTests(unittest.TestCase):
    def panel(self,db):
        p=m.Panel(db)
        p.timer.stop()
        self.addCleanup(p.deleteLater)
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
        from settings_ui import Settings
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
        from settings_ui import Settings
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
