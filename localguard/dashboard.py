from PySide6.QtCore import Qt, QSize, QTimer, QPoint, QTemporaryDir
from PySide6.QtGui import QColor, QBrush, QFont, QIcon
from PySide6.QtWidgets import *
import qtawesome as qa
import json
from localguard.usb_devices import describe
from localguard.disk_control import eligible
from pathlib import Path
from functools import lru_cache
from qtawesome.iconic_font import IconicFont

@lru_cache(maxsize=1)
def library():
    folder=Path(qa.__file__).parent/"fonts"
    return IconicFont(("mdi6","materialdesignicons6-webfont-6.9.96.ttf",
                       "materialdesignicons6-webfont-charmap-6.9.96.json",str(folder)))


CENTER = Qt.AlignCenter
PORTS = ["USB", "Type-C", "HDMI", "供电", "网口", "耳机"]
GLYPHS = ["usb", "usb-c-port", "hdmi-port", "power-plug-outline", "ethernet", "headphones"]


def icon(name, color):
    return library().icon("mdi6."+name, color=color)


def label(text="", role=""):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(role)
    return w


def row(*widgets):
    h = QHBoxLayout()
    h.setSpacing(12)
    for w in widgets:
        if w is None:
            h.addStretch()
        else:
            h.addWidget(w)
    return h


def button(text, fn, role=""):
    w = QPushButton(text)
    w.setObjectName(role)
    w.clicked.connect(fn)
    w.setCursor(Qt.PointingHandCursor)
    return w


def table(headers, sizes):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setShowGrid(False)
    t.setFrameShape(QFrame.NoFrame)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionMode(QAbstractItemView.NoSelection)
    t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(39)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    for i,size in enumerate(sizes):
        if size:
            t.setColumnWidth(i,size)
        else:
            t.horizontalHeader().setSectionResizeMode(i,QHeaderView.Stretch)
    return t


class Overlay(QLabel):
    defaults = dict(bg="",fg="#ffffff",size=11,opacity=100,top=True,locked=False,
                    visible=True,passthrough=True)

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.db = panel.db
        rec = self.db.execute("SELECT value FROM preferences WHERE name='overlay'").fetchone()
        self.opts = self.defaults | (json.loads(rec[0]) if rec else {})
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setTextFormat(Qt.RichText)
        self.setMargin(8)
        self.setText("LocalGuard")
        self.drag = None
        self.menu = QMenu()
        self.menu.addAction("打开设备与记录",panel.open_window)
        self.menu.addAction("隐藏悬浮条",lambda: self.change("visible",False))
        self.menu.addAction("悬浮条设置",lambda:panel.appearance(1))
        self.menu.addAction("退出 LocalGuard",QApplication.quit)

    def reset(self):
        self.opts = self.defaults.copy()
        self.apply()

    def change(self,key,value):
        self.opts[key] = value
        if key=="bg" and value:
            self.opts["fg"] = "#142036" if value=="#e5e7eb" else "#ffffff"
        self.apply()

    def save(self):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES ('overlay',?)",(json.dumps(self.opts),))

    def apply(self, persist=True):
        o = self.opts
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
        if o["top"]:
            flags |= Qt.WindowStaysOnTopHint
        if o["passthrough"]:
            flags |= Qt.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setWindowOpacity(o["opacity"]/100)
        self.setStyleSheet(f"background:{o['bg'] or 'transparent'};color:{o['fg']};font:{o['size']}pt 'Microsoft YaHei UI';")
        for action in self.menu.actions():
            if action.isCheckable():
                action.setChecked(o["top" if action.text()=="始终置顶" else "locked"])
        for action,key in [(self.panel.visibility,"visible"),(self.panel.mouse,"passthrough")]:
            action.blockSignals(True)
            action.setChecked(o[key])
            action.blockSignals(False)
        self.fit()
        self.setVisible(o["visible"])
        if persist:
            self.save()

    def fit(self):
        bottom = "pos" not in self.opts and self.opts.get("anchor") in ("bl","br")
        self.setMargin(0 if bottom else 8)
        self.setContentsMargins(8,3,8,3) if bottom else self.setContentsMargins(0,0,0,0)
        self.adjustSize()
        area = QApplication.primaryScreen().availableGeometry()
        if "pos" not in self.opts:
            anchor=self.opts.get("anchor","tr")
            dx=max(0,area.width()-self.width())
            dy=max(0,area.height()-self.height())
            mx,my=min(24,dx//2),min(24,dy//2)
            x=mx if anchor.endswith("l") else dx-mx
            y={"t":my,"m":dy//2,"b":max(0,dy-2)}.get(anchor[0],my)
            self.move(area.left()+x,area.top()+y)
            return
        pos = QPoint(*self.opts["pos"])
        screen = QApplication.screenAt(pos)
        if screen:
            area = screen.availableGeometry()
        self.move(max(area.left(),min(pos.x(),area.right()-self.width())),
                  max(area.top(),min(pos.y(),area.bottom()-self.height())))

    def stats(self,count,day,unknown,failed):
        totals = dict(self.db.execute("SELECT action,count(*) FROM events WHERE time>=? AND time<? GROUP BY action",(day,day+" 24:00:00")))
        status = ("重试中 " if failed else "") + (f"待关注 {unknown}" if unknown else "")
        color = "#ff923a" if status else "#17bd86"
        n = sum(totals.get(k,0) for k in ("接入","陌生接入","黑名单接入"))
        self.setText(f"连接信号 <b>{count}</b>　│　今日接入 <b>{n}</b>　│　移除 <b>{totals.get('移除',0)}</b>　│　监控 <b style='color:{color}'>{status or '正常'}</b>")
        if self.drag is None:
            self.fit()

    def mousePressEvent(self,e):
        if e.button()==Qt.RightButton:
            self.menu.popup(e.globalPosition().toPoint())
        elif not self.opts["locked"]:
            self.start_pos=self.pos()
            self.drag=e.globalPosition().toPoint()-self.pos()

    def mouseMoveEvent(self,e):
        if self.drag is not None:
            self.move(e.globalPosition().toPoint()-self.drag)

    def mouseReleaseEvent(self,e):
        if self.drag is not None:
            self.drag=None
            if self.pos()==self.start_pos:
                return
            self.opts.pop("anchor",None)
            self.opts["pos"]=[self.x(),self.y()]
            self.save()

    def mouseDoubleClickEvent(self,e):
        self.panel.open_window()


class Dashboard(QWidget):
    def build(self):
        self.assets=QTemporaryDir()
        self.setWindowTitle("LocalGuard  ·  v1.2.1-beta")
        self.setMinimumSize(850,615)
        self.resize(1120,min(780,QApplication.primaryScreen().availableGeometry().height()-55))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18,14,18,10)
        layout.setSpacing(12)
        self.status = label("●  监控中")
        self.settings = button("设置",lambda:self.appearance(0),"link")
        self.settings.setToolTip("界面外观与悬浮条")
        self.settings.setIconSize(QSize(26,26))
        layout.addLayout(row(label("端口监控","heading"),self.status,None,self.settings))
        band = QFrame(objectName="card")
        tiles = QHBoxLayout(band)
        tiles.setContentsMargins(4,10,4,10)
        self.tiles=[]
        for i,name in enumerate(PORTS):
            if i:
                tiles.addWidget(QFrame(objectName="line"))
            col=QVBoxLayout()
            col.setSpacing(2)
            image,title,state=label(),label(name,"port"),label()
            for w in (image,title,state):
                w.setAlignment(CENTER)
                col.addWidget(w)
            self.tiles.append((image,title,state))
            tiles.addLayout(col,1)
        layout.addWidget(band)
        self.badge=label()
        self.sound=QCheckBox("插拔提示音")
        from localguard.settings_ui import DEFAULTS
        rec=self.db.execute("SELECT value FROM preferences WHERE name='ui'").fetchone()
        self.ui=DEFAULTS | (json.loads(rec[0]) if rec else {})
        self.sound.setChecked(self.ui["sound"])
        self.sound.toggled.connect(self.save_ui)
        self.export_btn=button("导出 CSV",self.export)
        self.search=QLineEdit()
        self.search.setPlaceholderText("搜索设备、接口、时间")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(220)
        self.filter=QComboBox()
        self.filter.addItems(["全部事件","接入","移除","陌生接入","黑名单接入","规则日志","存储日志"])
        self.page=0
        self.previous=button("‹",lambda:self.turn(-1),"link")
        self.next_page=button("›",lambda:self.turn(1),"link")
        self.page_count=label()
        self.search.textChanged.connect(lambda:self.turn(0))
        self.filter.currentIndexChanged.connect(lambda:self.turn(0))
        self.live=table(["设备名称","厂商","设备类型","接口","信任状态","操作"],[0,115,120,90,120,244])
        self.history=table(["时间","事件","设备","接口"],[190,170,0,190])
        for title,items,t in [
            ("当前连接",[self.badge,None,button("设备档案与拓扑",self.profiles),button("备份",self.backup),button("信任与黑名单",self.list_trusted)],self.live),
            ("记录",[self.search,self.filter,self.previous,self.page_count,self.next_page,None,self.sound,self.export_btn],self.history)]:
            card=QFrame(objectName="card")
            col=QVBoxLayout(card)
            col.setContentsMargins(14,9,14,8)
            col.addLayout(row(label(title,"section"),*items))
            col.addWidget(t)
            layout.addWidget(card,1)
            t.cellDoubleClicked.connect(lambda r,c,target=t:self.details(target,r))
        self.coverage=label("检测存储卷…","muted")
        self.coverage.setToolTip("文件变更只覆盖带盘符的 USB 卷。读取、执行与拒绝访问依赖 Windows 生成并允许读取安全事件。")
        self.clock=label()
        self.reload_icon=label()
        layout.addLayout(row(self.reload_icon,label("事件监听  ·  每 2 秒复查","muted"),None,self.coverage,None,self.clock))
        self.tray=QSystemTrayIcon(self)
        self.tray.setToolTip("LocalGuard · 端口监控")
        self.overlay=Overlay(self)
        self.menu=QMenu(self)
        self.menu.addAction("打开设备与记录",self.open_window)
        self.visibility=self.menu.addAction("显示悬浮条")
        self.mouse=self.menu.addAction("鼠标穿透")
        for action in (self.visibility,self.mouse):
            action.setCheckable(True)
        self.visibility.toggled.connect(lambda v:self.overlay.change("visible",v))
        self.mouse.toggled.connect(lambda v:self.overlay.change("passthrough",v))
        self.menu.addAction("系统设置",lambda:self.appearance(0))
        self.menu.addAction("悬浮条设置",lambda:self.appearance(1))
        self.menu.addAction("隐藏到托盘",self.hide_all)
        self.menu.addSeparator()
        self.menu.addAction("退出 LocalGuard",QApplication.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(lambda reason:self.open_window() if reason==QSystemTrayIcon.Trigger else None)
        rec=self.db.execute("SELECT dark,accent FROM appearance WHERE id=1").fetchone()
        self.paint_theme(*(rec or (0,"#1261ec")))
        self.tray.show()
        self.overlay.apply()

    def open_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def hide_all(self):
        self.overlay.change("visible",False)
        self.hide()

    def closeEvent(self,e):
        e.ignore()
        self.hide()

    def save_ui(self):
        self.ui["sound"]=self.sound.isChecked()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES('ui',?)",(json.dumps(self.ui),))

    def appearance(self,tab=0):
        from localguard.settings_ui import Settings
        dialog=Settings(self,tab)
        dialog.exec()
        dialog.deleteLater()

    def paint_theme(self,dark,accent,persist=True):
        self.dark,self.accent=dark,accent
        if persist:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO appearance VALUES(1,?,?)",(dark,accent))
        bg,card,ink,muted,edge,band,self.ok,self.warn,self.pale,self.green,self.blue=(
            ("#101825","#1b2738","#edf3ff","#afbed4","#34455d","#26374c","#67e5b3","#ffc175","#493424","#143e33","#253e65")
            if dark else ("#f1f5fb","#ffffff","#14243e","#52647d","#d4dfed","#eaf0f8","#087853","#98480b","#fff4d9","#dcf6df","#e1edff"))
        bg=self.ui["background"] or bg
        ink=self.ui["ink"] or ink
        muted=self.ui["muted"] or muted
        size=self.ui["size"]
        for t in (self.live,self.history):
            t.verticalHeader().setDefaultSectionSize(max(39,size+27))
        self.muted,self.band=muted,band
        c=QColor(accent)
        light=(299*c.red()+587*c.green()+114*c.blue())>150000
        contrast="#101825" if light else "white"
        link=accent if light==bool(dark) else (c.lighter(175).name() if dark else c.darker(210).name())
        from localguard.settings_ui import contrast as ratio
        if min(ratio(link,card),ratio(link,bg))<3:
            link=ink
        self.link=link
        check=self.assets.filePath("check"+contrast.strip("#")+".png")
        icon("check",contrast).pixmap(20,20).save(check)
        self.setStyleSheet(f"""
            QWidget {{font: {size}px "Microsoft YaHei UI";color:{ink}}}
            QLabel,QCheckBox,QWidget#inline {{background:transparent}}
            QCheckBox::indicator:unchecked {{background:{card};border:1px solid {muted};border-radius:3px}}
            QCheckBox::indicator:checked {{background:{accent};image:url("{check}");border:1px solid {link};border-radius:3px}}
            QWidget#main,QDialog,QMessageBox {{background:{bg}}}
            QFrame#card,QMenu {{background:{card};border:1px solid {edge};border-radius:11px}}
            QTabWidget::pane {{background:{card};border:1px solid {edge};border-radius:8px}}
            QTabBar::tab {{padding:9px 18px;background:{band};border-bottom:2px solid {edge}}}
            QTabBar::tab:selected {{background:{card};color:{link};border-bottom:2px solid {link}}}
            QLineEdit,QComboBox,QSpinBox,QComboBox QAbstractItemView {{background:{card};color:{ink};padding:5px;border:1px solid {edge};border-radius:5px}}
            QFrame#line {{background:{edge};min-width:1px;max-width:1px}}
            QLabel#heading {{font-size:{size+12}px;font-weight:700}}
            QLabel#section {{font-size:{size+5}px;font-weight:700}}
            QLabel#port {{font-size:{size+2}px;font-weight:600}}
            QLabel#muted {{color:{muted}}}
            QCheckBox {{spacing:7px}}
            QCheckBox::indicator {{width:16px;height:16px}}
            QPushButton {{border:1px solid {link};border-radius:6px;padding:4px 12px;color:{link};font-weight:600}}
            QPushButton#link {{border:none;padding:2px 6px}}
            QPushButton#primary {{color:{contrast};background:{accent};border:none}}
            QPushButton:checked {{color:{contrast};background:{accent};border:1px solid {accent}}}
            QPushButton:hover:!checked,QMenu::item:selected {{background:{band}}}
            QMenu::item {{padding:7px 28px}}
            QHeaderView::section {{background:{band};padding:6px 10px;border:none;font-weight:600}}
            QTreeWidget {{background:{card};border:1px solid {edge}}}
            QTreeWidget::item {{padding:5px}}
            QTreeWidget::item:selected {{color:{ink};background:{band}}}
            QTableWidget {{background:{card};border:none;outline:0}}
            QTableWidget::item:selected {{color:{ink}}}
            QTableWidget::item {{border-bottom:1px solid {edge}}}
            QScrollBar:vertical {{background:{card};width:9px}}
            QScrollBar::handle:vertical {{background:{edge};min-height:24px;border-radius:4px}}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0}}
        """)
        self.setWindowIcon(QApplication.windowIcon())
        self.tray.setIcon(icon("shield-check",accent))
        self.settings.setIcon(icon("cog-outline",muted))
        self.export_btn.setIcon(icon("download-outline",link))
        self.reload_icon.setPixmap(icon("refresh",muted).pixmap(19,19))
        self.clock.setStyleSheet("color:"+muted)
        for i,(image,_,_) in enumerate(self.tiles):
            image.setPixmap(icon(GLYPHS[i],muted).pixmap(34,34))
        self.refresh()
        self.render_live()
        self.update_tiles(self.pending)
        self.status_style()

    def status_style(self):
        self.status.setText("●  "+("部分重试" if self.failed else "监控中"))
        self.status.setToolTip("、".join(self.failed))
        self.pill(self.status,self.warn if self.failed else self.ok,self.pale if self.failed else self.green)

    def update_tiles(self,sources):
        for i,(_,title,value) in enumerate(self.tiles):
            name=PORTS[i]
            data=sources.get(["USB","USB","显示接口","供电","网口","耳机"][i])
            active=bool(data)
            text="已连接" if active else "未连接"
            if data is None:
                text="未知"
            elif i==0:
                text=f"{len(data)} 个设备"
            elif i==1:
                active=sum(kind.startswith("Type-C") for _,kind in data.values())
                text=f"{active} 个设备" if active else "未确认"
            elif i==2:
                kinds=sorted({kind for _,kind in data.values()})
                name=kinds[0] if len(kinds)==1 else ("显示接口" if kinds else "HDMI")
                if len(kinds)>1:
                    text=f"{len(data)} 个设备"
                title.setToolTip(" / ".join(kinds))
            title.setText(name)
            value.setText(text)
            value.setStyleSheet("color:"+(self.ok if active else self.muted))

    def pill(self,w,fg,bg):
        w.setStyleSheet(f"color:{fg};background:{bg};border-radius:12px;padding:3px 11px;font-weight:600")

    def cell(self,t,r,c,text,highlight=False,glyph=None):
        item=QTableWidgetItem(text)
        item.setToolTip(text)
        if highlight:
            item.setBackground(QBrush(QColor(self.pale)))
        if glyph:
            item.setIcon(icon(glyph,self.muted))
            t.setIconSize(QSize(24,24))
        t.setItem(r,c,item)

    def inline(self,t,r,c,w):
        box=QWidget(objectName="inline")
        h=QHBoxLayout(box)
        h.setContentsMargins(9,3,5,3)
        h.addWidget(w,0,Qt.AlignVCenter)
        h.addStretch()
        t.setCellWidget(r,c,box)

        if t==self.live and r<len(self.live_rows) and self.live_rows[r][2]=="陌生":
            box.setStyleSheet(f"QWidget#inline {{background:{self.pale};border-bottom:1px solid {self.band}}}")

    def chip(self,t,r,c,text):
        w=label(text)
        colors={"已禁用":("#bb2233","#ffe1e6"),"未确认":(self.warn,self.pale),"接入":(self.ok,self.green),"已信任":(self.ok,self.green),
                "仅告警":("#cc243b","#ffe1e6"),"黑名单":("#cc243b","#ffe1e6"),"黑名单接入":("#cc243b","#ffe1e6"),"限时信任":(self.link,self.blue),"本次信任":(self.link,self.blue),"陌生":(self.warn,self.pale),
                "陌生接入":(self.warn,self.pale)}
        self.pill(w,*colors.get(text,(self.muted,self.band)))
        if text=="陌生": self.pill(w,self.warn,"#66451b" if self.dark else "#ffe7ae")
        self.inline(t,r,c,w)

    def render_live(self):
        self.unknown={k for k in self.old if self.trust_state(k) in ("陌生","黑名单")}
        self.badge.setVisible(bool(self.unknown))
        self.badge.setText(f"{len(self.unknown)} 个待关注设备")
        self.pill(self.badge,self.warn,self.pale)
        t=self.live
        t.setRowCount(0)
        t.setRowCount(len(self.old))
        self.live_rows=[]
        for r,(key,(name,kind)) in enumerate(sorted(self.old.items())):
            state=self.trust_state(key)
            self.live_rows.append((name,kind,state,key))
            name=self.aliases.get(key) or name
            port="耳机" if key.startswith("JACK:") else kind.split(" · ")[0]
            vendor,category=describe(kind)
            glyph={"耳机":"headphones","以太网":"ethernet","供电":"power-plug-outline"}.get(port,"monitor")
            if port in ("USB","Type-C"):
                glyph="usb-flash-drive-outline" if "storage" in kind.lower() else "usb"
                if "鼠标" in category or "鼠标" in name or "mouse" in name.lower():
                    glyph="mouse"
                elif "键盘" in category:
                    glyph="keyboard-outline"
                elif "存储" in category:
                    glyph="usb-flash-drive-outline"
            for col,text in enumerate([name,vendor,category,port,"","—" if state=="默认信任" else ""]):
                self.cell(t,r,col,text,key in self.unknown,glyph if col==0 and key not in self.unknown else None)
                if key in self.unknown and col<4:
                    t.item(r,col).setText("")
                    line=label(text)
                    if col==0:
                        line.setPixmap(icon(glyph,self.muted).pixmap(24,24))
                    self.inline(t,r,col,line)
                    container=t.cellWidget(r,col)
                    container.setStyleSheet(f"QWidget#inline {{background:{self.pale};border-bottom:1px solid {self.band}}}")
                    if col==0:
                        container.layout().insertWidget(1,label(name))
                        container.layout().activate()
                    container.setAttribute(Qt.WA_TransparentForMouseEvents)
            if key in self.restricted:
                self.chip(t,r,4,self.disk_status.get(key,"待核实"))
                btn=button("恢复访问",lambda checked=False,k=key:self.disk_action(k),"link")
                btn.setEnabled(key not in self.tasks)
                self.inline(t,r,5,btn)
                continue
            self.chip(t,r,4,"仅告警" if state=="黑名单" and eligible(key,self.old[key]) else state)
            if state!="默认信任":
                approve=state=="陌生"
                btn=button("信任设备" if approve else "撤销规则",
                           lambda checked=False,k=key:self.decision(k),"primary" if approve else "link")
                self.inline(t,r,5,btn)
                if state=="黑名单":
                    btn.setText("移出黑名单")
                    if eligible(key,self.old[key]):
                        deny=button("禁止访问",lambda checked=False,k=key:self.disk_action(k),"link")
                        deny.setStyleSheet("color:#dc4141")
                        t.cellWidget(r,5).layout().insertWidget(1,deny)
                elif self.identifiable(key):
                    block=button("加入黑名单",lambda checked=False,k=key:self.confirm_blacklist(k),"link")
                    block.setStyleSheet(f"color:{self.warn}")
                    block.setToolTip("替换现有规则，再次接入时告警，不禁用设备")
                    t.cellWidget(r,5).layout().insertWidget(1,block)

    def turn(self,delta):
        self.page=max(0,self.page+delta) if delta else 0
        self.refresh()

    def refresh(self):
        action=self.filter.currentText()
        audit=action=="规则日志"
        source="audit" if audit else "events"
        columns="time,action,name,'规则',device" if audit else "*"
        files=action=="存储日志"
        if files:
            source="file_events"
            columns="time,action,path,root||' '||volume,serial||char(10)||destination||char(10)||detail"
        self.history.setHorizontalHeaderLabels(["时间","操作","文件路径","存储卷"] if files else ["时间","事件","设备","接口"])
        self.history.setColumnWidth(0,218 if files else 190)
        self.search.setPlaceholderText("路径、卷标、进程" if files else "设备、接口、时间")
        self.export_btn.setToolTip("导出全部"+("存储日志" if files else "规则日志" if audit else "插拔记录")+"，不受搜索条件限制")
        query=" FROM "+source
        conditions=[]
        args=[]
        if self.search.text():
            fields="time||action||name||device" if audit else "time||action||name||device||kind"
            if files:
                fields="time||action||path||destination||root||volume||serial||detail"
            conditions.append(f"instr(lower({fields}),lower(?))>0")
            args.append(self.search.text())
        if not audit and not files and self.filter.currentIndex():
            conditions.append("action=?")
            args.append(action)
        if conditions:
            query+=" WHERE "+" AND ".join(conditions)
        count=self.db.execute("SELECT count(*)"+query,args).fetchone()[0]
        pages=max(1,(count+49)//50)
        self.page=min(self.page,pages-1)
        self.previous.setEnabled(self.page>0)
        self.next_page.setEnabled(self.page+1<pages)
        self.page_count.setText(f"{self.page+1}/{pages}")
        self.logs=self.db.execute("SELECT "+columns+query+" ORDER BY rowid DESC LIMIT 50 OFFSET ?",[*args,self.page*50]).fetchall()
        t=self.history
        t.setRowCount(0)
        t.setRowCount(len(self.logs))
        for r,(time,action,name,kind,key) in enumerate(self.logs):
            for c,text in enumerate((time,"",name,kind.split(" · ")[0])):
                self.cell(t,r,c,text)
            self.chip(t,r,1,action)

    def profiles(self):
        from localguard.profiles import topology
        topology(self)

    def details(self,t,r):
        if t==self.live:
            from localguard.profiles import edit
            edit(self,self.live_rows[r][-1])
            return
        record=(self.logs if t==self.history else self.live_rows)[r]
        box=QMessageBox(self)
        box.setTextFormat(Qt.PlainText)
        box.setWindowTitle("设备详情")
        if t==self.history and self.filter.currentText()=="存储日志":
            serial,destination,detail=record[4].split("\n",2)
            box.setWindowTitle("存储操作详情")
            box.setText("\n\n".join(x for x in [*record[:4],"卷序列号 "+serial,destination,detail] if x))
            box.exec()
            return
        kind=record[3] if t==self.history else record[1]
        vendor,category=describe(kind)
        extra=f"设备类型　{category}\n厂商　{vendor}"
        if "厂商=" in kind:
            extra+="\n厂商和产品名来自 USB 描述符，可能与零售品牌不同。"
        box.setText("\n\n".join([*record,extra]))
        box.exec()
