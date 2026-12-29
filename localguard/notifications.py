"""Non-activating device alerts, one live connection at a time."""
from datetime import datetime
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QVBoxLayout, QWidget
from localguard.usb_devices import describe
from localguard.disk_control import eligible
from localguard.dashboard import button, icon, label, row


class DeviceNotice(QWidget):
    def __init__(self, panel):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint |
                         Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.panel = panel
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("LocalGuard · 设备提醒")
        self.queue = {}
        self.current = None
        self.pressed_key = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        self.setFixedWidth(398)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        card = QFrame(objectName="card")
        layout.addWidget(card)
        body = QVBoxLayout(card)
        body.setContentsMargins(16, 12, 16, 14)
        body.setSpacing(8)
        self.symbol = label()
        self.heading = label("", "port")
        self.counter = label("", "muted")
        self.close_btn = button("", self.dismiss, "link")
        self.close_btn.setToolTip("稍后处理，保留待关注状态")
        body.addLayout(row(self.symbol, self.heading, None, self.counter, self.close_btn))
        self.device = label("", "section")
        self.info = label("", "muted")
        self.hint = label()
        self.hint.setWordWrap(True)
        for w in (self.device, self.info, self.hint):
            body.addWidget(w)
        self.session = button("本次信任", lambda: self.choose("本次信任"))
        self.always = button("永久信任", lambda: self.choose("永久信任"))
        self.block = button("加入黑名单", lambda: self.choose("黑名单"))
        self.review = button("查看设备", self.review_device, "link")
        for action in (self.session,self.always,self.block):
            action.pressed.connect(self.remember_key)
        self.block.setToolTip("只告警，不禁用设备")
        body.addLayout(row(self.session, self.always, self.block, None, self.review))

    def sync(self, added=(), expired=()):
        p = self.panel
        if p.ui["quiet"] or not p.ui["popup"]:
            self.queue.clear()
        else:
            for key in list(self.queue):
                if key not in p.unknown or self.queue[key][0] != p.old.get(key):
                    self.queue.pop(key)
            for key in sorted(set(added) | set(expired)):
                if key in p.unknown:
                    self.queue[key] = (p.old[key], datetime.now().strftime("%H:%M:%S"), key in expired)
        self.counter.setText(f"另有 {len(self.queue)-1} 台" if len(self.queue)>1 else "")
        key = next(iter(self.queue), None)
        if key is None:
            self.timer.stop()
            self.hide()
            self.current = None
        elif key != self.current:
            self.current = key
            self.display()

    def display(self):
        p, key = self.panel, self.current
        (name, kind), stamp, expired = self.queue[key]
        denied = p.trust_state(key) == "黑名单"
        identified = p.identifiable(key)
        self.setStyleSheet(p.styleSheet()+" QPushButton {padding:5px 7px;font-size:13px;}")
        color = "#ef5350" if denied else p.warn
        self.symbol.setPixmap(icon("shield-alert-outline", color).pixmap(24,24))
        self.close_btn.setIcon(icon("close", p.muted))
        self.heading.setText("LocalGuard  ·  "+("黑名单设备" if denied else "信任已到期" if expired else "发现陌生设备"))
        self.heading.setStyleSheet("color:"+color)
        self.device.setText(self.device.fontMetrics().elidedText(name, Qt.ElideRight, 354))
        self.device.setToolTip(name+"\n"+kind+"\n"+key)
        vendor,category=describe(kind)
        summary=" · ".join([kind.split(" · ")[0],category]+([vendor] if vendor!="未知" else [])+[stamp])
        self.info.setText(self.info.fontMetrics().elidedText(summary,Qt.ElideRight,350))
        self.info.setToolTip(summary)
        self.hint.setText("此设备在黑名单中，当前仅告警，未阻止使用。" if denied else
                          "仅对确认过的设备授权。黑名单仅告警。" if identified else
                          "无法识别唯一身份，只能信任本次连接。")
        self.session.setVisible(not denied)
        self.always.setVisible(identified and not denied)
        disk=eligible(key,p.old[key])
        self.block.setText("禁止访问" if denied and disk else "加入黑名单")
        self.block.setToolTip("选择禁止访问或仅告警" if disk else "只告警，不禁用设备")
        self.block.setVisible(identified and (not denied or disk))
        if disk:
            self.hint.setText("当前仅告警。可选择禁止访问此磁盘。" if denied else "加入黑名单时可选择禁止访问或仅告警。")
        self.adjustSize()
        area = QApplication.primaryScreen().availableGeometry()
        x = area.right()-self.width()-15
        y = area.bottom()-self.height()-15
        if p.overlay.isVisible() and p.overlay.geometry().intersects(self.geometry().translated(x-self.x(), y-self.y())):
            y = p.overlay.y()-self.height()-10
        self.move(x, max(area.top(), y))
        self.show()
        self.arm()

    def arm(self):
        self.timer.stop()
        seconds = self.panel.ui["notice_seconds"]
        if seconds and not self.underMouse():
            self.timer.start(seconds*1000)

    def enterEvent(self, event):
        self.timer.stop()

    def leaveEvent(self, event):
        if self.current:
            self.arm()

    def dismiss(self):
        self.queue.pop(self.current, None)
        self.sync()

    def review_device(self):
        self.panel.open_window()
        self.dismiss()

    def remember_key(self):
        self.pressed_key=self.current

    def choose(self, mode):
        key, p = self.current, self.panel
        if key != self.pressed_key:
            return
        if mode=="黑名单" and key in self.queue and eligible(key,p.old.get(key)):
            self.timer.stop()
            self.hide()
            p.open_window()
            p.disk_action(key,choose=p.trust_state(key)=="陌生")
            if self.current==key:
                self.dismiss()
            return
        if (key not in self.queue or p.old.get(key) != self.queue[key][0]
                or p.trust_state(key) != "陌生"):
            self.dismiss()
            return
        if not any(key in data for data in p.pending.values()):
            self.hint.setText("设备状态待确认，请等待下次扫描。")
            return
        if mode != "本次信任" and not p.identifiable(key):
            return
        p.set_trust(key, True, mode)
