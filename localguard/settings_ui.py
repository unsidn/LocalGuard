"""LocalGuard appearance preferences. Changes stay in the dialog until saved."""
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QGridLayout, QButtonGroup, QVBoxLayout, QFormLayout, QWidget, QTabWidget,
    QGraphicsOpacityEffect, QCheckBox, QSpinBox, QComboBox, QColorDialog, QMessageBox)
from localguard.dashboard import button, label, row, icon

DEFAULTS = dict(size=14, ink="", muted="", background="", sound=True, popup=True, quiet=False, notice_seconds=12)


def contrast(a,b):
    def luminance(value):
        rgb = QColor(value).getRgbF()[:3]
        return sum(weight*(v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4)
                   for v,weight in zip(rgb,(.2126,.7152,.0722)))
    x,y = sorted([luminance(a),luminance(b)])
    return (y+.05)/(x+.05)


class Settings(QDialog):
    def __init__(self,panel,tab=0):
        super().__init__(panel)
        self.panel=panel
        self.setWindowTitle("LocalGuard · 系统设置")
        self.setMinimumWidth(510)
        self.original=(panel.dark,panel.accent,panel.ui.copy(),panel.overlay.opts.copy())
        self.loading=True
        self.repaint_timer=QTimer(self)
        self.repaint_timer.setSingleShot(True)
        self.repaint_timer.timeout.connect(self.preview_theme)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(18,16,18,16)
        layout.setSpacing(14)
        self.tabs=QTabWidget()
        layout.addWidget(self.tabs)
        self.colors={}
        self.pickers={}
        self.flags={}
        ui=self.page("界面外观","palette-outline")
        self.theme=QComboBox()
        self.theme.addItems(["浅色","深色"])
        ui.addRow("显示模式",self.theme)
        self.color(ui,"accent","主题色")
        choices=row()
        for name,value in [("海蓝","#1261ec"),("松绿","#008572"),("紫罗兰","#824acc"),("琥珀","#c76510")]:
            b=button(name,lambda checked=False,v=value:self.set_color("accent",v),"link")
            b.setIcon(icon("circle",value))
            choices.addWidget(b)
        ui.addRow("",choices)
        for key,name in [("background","窗口背景"),("ink","正文颜色"),("muted","辅助文字与图标")]:
            self.color(ui,key,name)
        self.size=self.spin(ui,"界面字号",12,18," px")
        self.preview=label()
        self.preview.setAlignment(Qt.AlignCenter)
        ui.addRow(self.preview)
        self.sound=QCheckBox("设备插拔提示音")

        bar=self.page("悬浮条","dock-top")
        for key,name in [("visible","显示悬浮条"),("passthrough","鼠标穿透"),("top","始终置顶"),("locked","锁定位置"),("transparent","透明背景")]:
            self.flags[key]=QCheckBox(name)
        bar.addRow(self.flags["visible"],self.flags["passthrough"])
        bar.addRow(self.flags["top"],self.flags["locked"])
        bar.addRow(self.flags["transparent"])
        self.color(bar,"bg","背景颜色")
        self.color(bar,"fg","字体颜色")
        self.bar_size=self.spin(bar,"悬浮条字号",8,22," pt")
        self.opacity=self.spin(bar,"整体不透明度",30,100," %")
        self.sample=label("连接信号  3   │   今日接入  2")
        self.effect=QGraphicsOpacityEffect(self.sample)
        self.sample.setGraphicsEffect(self.effect)
        self.sample.setAlignment(Qt.AlignCenter)
        bar.addRow(self.sample)
        grid=QGridLayout()
        grid.setSpacing(5)
        self.positions=QButtonGroup(self)
        self.buttons={}
        for i,(key,name) in enumerate(zip(("tl","tr","ml","mr","bl","br"),
                                          ("左上","右上","左中","右中","左下","右下"))):
            btn=button(name,lambda checked=False,k=key:self.place(k))
            btn.setCheckable(True)
            self.positions.addButton(btn)
            self.buttons[key]=btn
            grid.addWidget(btn,i//2,i%2)
        self.position_label=label("屏幕位置")
        bar.addRow(self.position_label,grid)
        bar.addRow(label("关闭鼠标穿透并解除锁定后，可拖动至自定义位置。","muted"))
        bar.setVerticalSpacing(7)
        alerts=self.page("通知提醒","bell-outline")
        self.popup=QCheckBox("显示陌生设备和黑名单弹窗")
        self.quiet=QCheckBox("免打扰（暂停弹窗和提示音）")
        alerts.addRow(self.popup)
        self.duration=self.spin(alerts,"显示时长",0,120," 秒")
        self.duration.setSpecialValueText("手动关闭")
        alerts.addRow(self.sound)
        alerts.addRow(self.quiet)
        alerts.addRow(label("鼠标移入时暂停计时，移出后重新计时。","muted"))
        alerts.addRow(label("关闭通知不影响监控、历史记录和悬浮条提醒。","muted"))
        layout.addLayout(row(button("恢复默认",lambda:self.load(True)),None,
                             button("取消",self.reject),button("保存设置",self.accept,"primary")))
        self.load(False)
        self.theme.currentIndexChanged.connect(self.mode_changed)
        for flag in (*self.flags.values(),self.sound):
            flag.toggled.connect(self.preview_colors)
        for spin in (self.size,self.bar_size,self.opacity):
            spin.valueChanged.connect(self.preview_colors)
        self.tabs.setCurrentIndex(tab)

    def page(self,name,glyph):
        widget=QWidget()
        self.tabs.addTab(widget,icon(glyph,self.panel.link),name)
        form=QFormLayout(widget)
        form.setContentsMargins(16,12,16,12)
        form.setSpacing(12)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        return form

    def spin(self,page,name,lo,hi,suffix):
        w=QSpinBox()
        w.setRange(lo,hi)
        w.setSuffix(suffix)
        page.addRow(name,w)
        return w

    def color(self,page,key,title):
        def pick():
            original=self.colors[key]
            picker=QColorDialog(QColor(original),self)
            picker.setWindowTitle(title)
            picker.setOption(QColorDialog.DontUseNativeDialog)
            picker.currentColorChanged.connect(lambda v:self.set_color(key,v.name()))
            if not picker.exec():
                self.set_color(key,original)
            picker.deleteLater()
        b=button("",pick)
        self.pickers[key]=b
        page.addRow(title,b)

    def place(self,key):
        self.anchor=key
        self.position_label.setText("屏幕位置")
        self.preview_colors()

    def load(self,reset):
        self.loading=True
        p=self.panel
        cfg=DEFAULTS if reset else p.ui
        o=p.overlay.defaults if reset else p.overlay.opts
        self.anchor=None if "pos" in o else o.get("anchor","tr")
        if self.anchor:
            self.buttons[self.anchor].setChecked(True)
        self.position_label.setText("屏幕位置" if self.anchor else "自定义位置")
        self.theme.blockSignals(True)
        self.theme.setCurrentIndex(0 if reset else int(p.dark))
        self.theme.blockSignals(False)
        self.colors=dict(accent="#1261ec" if reset else p.accent,fg=o["fg"],bg=o["bg"] or "#23283e")
        self.colors.update(self.base())
        for k in self.base():
            self.colors[k]=cfg[k] or self.colors[k]
        for key,w in self.flags.items():
            w.setChecked(not o["bg"] if key=="transparent" else o[key])
        self.popup.setChecked(cfg["popup"])
        self.quiet.setChecked(cfg["quiet"])
        self.duration.setValue(cfg["notice_seconds"])
        self.sound.setChecked(True if reset else p.sound.isChecked())
        self.size.setValue(cfg["size"])
        self.bar_size.setValue(o["size"])
        self.opacity.setValue(o["opacity"])
        self.loading=False
        self.preview_colors()

    def base(self):
        return (dict(ink="#edf3ff",muted="#afbed4",background="#101825") if self.theme.currentIndex()
                else dict(ink="#14243e",muted="#52647d",background="#f1f5fb"))

    def mode_changed(self):
        self.colors.update(self.base())
        self.preview_colors()

    def set_color(self,key,color):
        self.colors[key]=color
        self.preview_colors()

    def preview_colors(self):
        if self.loading:
            return
        c=self.colors
        for k,b in self.pickers.items():
            b.setText(c[k].upper())
            b.setIcon(icon("circle",c[k]))
        self.preview.setText("端口监控     ·     USB   2 个设备")
        self.preview.setStyleSheet(f"padding:10px;border-radius:8px;background:{c['background']};color:{c['ink']};font-size:{self.size.value()}px")
        transparent=self.flags["transparent"].isChecked()
        self.pickers["bg"].setEnabled(not transparent)
        bg="#657185" if transparent else c["bg"]
        self.sample.setStyleSheet(f"padding:9px;border-radius:8px;background:{bg};color:{c['fg']};font-size:{self.bar_size.value()}pt")
        self.effect.setOpacity(self.opacity.value()/100)
        self.sample.setToolTip("透明背景以灰色桌面示意" if transparent else "悬浮条示例")

        p=self.panel
        with QSignalBlocker(p.sound):
            p.sound.setChecked(self.sound.isChecked())
        opts=p.overlay.opts.copy()
        opts.update({k:w.isChecked() for k,w in self.flags.items() if k!="transparent"})
        opts.update(bg="" if transparent else c["bg"],fg=c["fg"],
                    size=self.bar_size.value(),opacity=self.opacity.value())
        if self.anchor:
            opts.pop("pos",None)
            opts["anchor"]=self.anchor
        if opts!=p.overlay.opts:
            p.overlay.opts=opts
            p.overlay.apply(persist=False)
        self.repaint_timer.start(65)

    def preview_theme(self):
        p=self.panel
        dark=self.theme.currentIndex()
        c=self.colors
        if not self.readable():
            return
        ui={k:c[k] for k in self.base()}
        ui.update(popup=self.popup.isChecked(),quiet=self.quiet.isChecked(),notice_seconds=self.duration.value())
        ui.update(size=self.size.value(),sound=self.sound.isChecked())
        if (dark,c["accent"],ui)!=(p.dark,p.accent,p.ui):
            p.ui=ui
            p.paint_theme(dark,c["accent"],persist=False)

    def readable(self):
        c=self.colors
        card="#1b2738" if self.theme.currentIndex() else "#ffffff"
        return all(contrast(c[k],bg)>=3 for k in ("ink","muted") for bg in (card,c["background"]))

    def reject(self):
        self.repaint_timer.stop()
        p=self.panel
        dark,accent,p.ui,p.overlay.opts=self.original
        with QSignalBlocker(p.sound):
            p.sound.setChecked(p.ui["sound"])
        p.paint_theme(dark,accent,persist=False)
        p.overlay.apply(persist=False)
        super().reject()

    def accept(self):
        p=self.panel
        dark=self.theme.currentIndex()
        c=self.colors
        card="#1b2738" if dark else "#ffffff"
        if any(contrast(c[k],bg)<3 for k in ("ink","muted") for bg in (card,c["background"])):
            QMessageBox.warning(self,"文字对比度较低","请调整正文、辅助文字或背景颜色，让文字在窗口和卡片上都清晰可读。")
            return
        if not self.flags["transparent"].isChecked() and contrast(c["fg"],c["bg"])<3:
            QMessageBox.warning(self,"悬浮条对比度较低","请增加悬浮条文字与背景的色差。")
            return
        self.repaint_timer.stop()
        self.preview_theme()
        p.save_ui()
        p.notice.sync()
        if p.notice.current:
            p.notice.display()
        with p.db:
            p.db.execute("INSERT OR REPLACE INTO appearance VALUES(1,?,?)",(dark,c["accent"]))
        p.overlay.save()
        super().accept()
