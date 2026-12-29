"""Device profiles and observed USB topology."""
import json
import re
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QFormLayout,QLineEdit,QTreeWidget,
                               QTreeWidgetItem,QTabWidget,QWidget,QMessageBox,QHeaderView)
from localguard.dashboard import label,button,row,icon
from localguard.usb_devices import describe


def initialize(panel):
    panel.db.execute("""CREATE TABLE IF NOT EXISTS profiles(
        device TEXT PRIMARY KEY,name TEXT,kind TEXT,first_seen TEXT,last_seen TEXT,
        metadata TEXT DEFAULT '{}',alias TEXT DEFAULT '',owner TEXT DEFAULT '',note TEXT DEFAULT '')""")
    with panel.db:
        panel.db.execute("""INSERT OR IGNORE INTO profiles(device,name,kind,first_seen,last_seen)
            SELECT e.device,e.name,e.kind,g.first,g.last FROM events e JOIN
            (SELECT device,min(time) first,max(time) last,max(rowid) newest FROM events GROUP BY device) g
            ON e.rowid=g.newest""")
    panel.aliases=dict(panel.db.execute("SELECT device,alias FROM profiles WHERE alias<>''"))
    panel.metadata={}
    panel.observed=set()


def observe(panel,pending,now):
    live={key:item for group in pending.values() for key,item in group.items()}
    meta=getattr(pending.get("USB"),"metadata",{})
    changes=[]
    for key,(name,kind) in live.items():
        details=meta.get(key,{})
        if key not in panel.observed or panel.old.get(key)!=(name,kind) or panel.metadata.get(key,{})!=details:
            changes.append((key,name,kind,now,now,json.dumps(details,ensure_ascii=False)))
    if changes:
        with panel.db:
            panel.db.executemany("""INSERT INTO profiles(device,name,kind,first_seen,last_seen,metadata)
                VALUES(?,?,?,?,?,?) ON CONFLICT(device) DO UPDATE SET name=excluded.name,
                kind=excluded.kind,last_seen=excluded.last_seen,metadata=excluded.metadata""",changes)
    panel.observed.update(live)
    panel.metadata.update(meta)


def edit(panel,key,parent=None):
    rec=panel.db.execute("SELECT name,kind,first_seen,last_seen,metadata,alias,owner,note FROM profiles WHERE device=?",(key,)).fetchone()
    if not rec:
        return
    name,kind,first,last,raw,alias,owner,note=rec
    data=json.loads(raw)
    vendor,category=describe(kind)
    win=QDialog(parent or panel)
    win.setWindowTitle("设备档案")
    win.resize(640,540)
    body=QVBoxLayout(win)
    body.addWidget(label(alias or name,"section"))
    state=panel.trust_state(key)
    if key in panel.restricted:
        state="禁止访问 · "+panel.disk_status.get(key,"待核实")
    body.addWidget(label(("在线" if key in panel.old else "离线 · 最近记录")+"   /   "+category+"   /   "+state,"muted"))
    tabs=QTabWidget()
    body.addWidget(tabs)
    def section(title):
        page=QWidget()
        tabs.addTab(page,title)
        form=QFormLayout(page)
        form.setSpacing(10)
        return form
    def field(form,title,value):
        text=label(str(value or "未知"))
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text.setWordWrap(True)
        form.addRow(title,text)
    basic=section("设备信息")
    field(basic,"系统名称",name)
    field(basic,"厂商",vendor)
    field(basic,"接口",kind.split(" · ")[0])
    match=re.search(r"VID_([A-F0-9]{4})&PID_([A-F0-9]{4})",key,re.I)
    if match:
        field(basic,"VID / PID"," / ".join(match.groups()))
        field(basic,"设备序列号",data.get("serial") or "设备未提供或无法读取")
        field(basic,"端口位置",data.get("location"))
        field(basic,"上级路径"," → ".join(n[1] for n in data.get("parents",[])))
    field(basic,"实例标识",key)
    field(basic,"系统分类",kind)
    if "存储" in category or data.get("volumes"):
        disk=section("存储卷")
        if not data.get("volumes"):
            field(disk,"状态","未找到能与此设备可靠匹配的已挂载卷")
        for v in data.get("volumes",[]):
            field(disk,v["root"]+" "+v["label"],f"{v['fs']}   ·   卷序列号 {v['serial']}   ·   可用 {v['free']/2**30:.2f} / 总计 {v['total']/2**30:.2f} GiB")
    stats=section("接入历史")
    count,recent,removed=panel.db.execute("""SELECT count(*) FILTER(WHERE action LIKE '%接入'),
        max(time) FILTER(WHERE action LIKE '%接入'),max(time) FILTER(WHERE action='移除') FROM events WHERE device=?""",(key,)).fetchone()
    for title,value in [("首次记录",first),("最近接入",recent),("最近移除",removed),("累计接入",f"{count} 次")]:
        field(stats,title,value)
    field(stats,"统计说明","只统计监控实际捕获的接入，启动时已连接的设备不重复计数。")
    recent_list=QTreeWidget()
    recent_list.setHeaderLabels(["最近 20 条记录","事件"])
    recent_list.setColumnWidth(0,230)
    for ts,event in panel.db.execute("SELECT time,action FROM events WHERE device=? ORDER BY rowid DESC LIMIT 20",(key,)):
        QTreeWidgetItem(recent_list,[ts,event])
    stats.addRow(recent_list)
    notes=section("备注")
    edits=[]
    for title,value,length in [("自定义名称",alias,48),("所属人员",owner,64),("用途与备注",note,256)]:
        entry=QLineEdit(value)
        entry.setMaxLength(length)
        notes.addRow(title,entry)
        edits.append(entry)
    field(notes,"说明","备注按 Windows 实例标识保存。仅有接口信号时，备注属于接口。清空自定义名称即可恢复系统名称。")
    def save():
        values=[e.text().strip() for e in edits]
        with panel.db:
            panel.db.execute("UPDATE profiles SET alias=?,owner=?,note=? WHERE device=?",(*values,key))
        panel.aliases[key]=values[0]
        panel.render_live()
        win.accept()
    body.addLayout(row(button("编辑备注",lambda:tabs.setCurrentIndex(tabs.count()-1),"link"),None,
                       button("关闭",win.reject),button("保存备注",save,"primary")))
    win.exec()
    win.deleteLater()


def topology(panel):
    win=QDialog(panel)
    win.setWindowTitle("设备档案与 USB 拓扑")
    win.resize(860,540)
    layout=QVBoxLayout(win)
    search=QLineEdit()
    search.setPlaceholderText("搜索设备、厂商、备注、所属人员或实例 ID")
    tabs=QTabWidget()
    history=QTreeWidget()
    tree=QTreeWidget()
    for widget,title,headers in [(history,"全部设备",["设备 / 自定义名称","类型","所属人员","状态","首次记录"]),
                                  (tree,"USB 拓扑",["设备与上级节点","类型","位置"])]:
        tabs.addTab(widget,title)
        widget.setHeaderLabels(headers)
        widget.header().setSectionResizeMode(0,QHeaderView.Stretch)
        widget.setColumnWidth(len(headers)-1,180)
        widget.setAlternatingRowColors(False)
    def reload():
        history.clear()
        tree.clear()
        query=search.text().strip().casefold()
        hubs={}
        for key,name,kind,alias,owner,note,first in panel.db.execute("SELECT device,name,kind,alias,owner,note,first_seen FROM profiles ORDER BY last_seen DESC"):
            if query not in " ".join((key,name,kind,alias,owner,note)).casefold():
                continue
            category=describe(kind)[1]
            display=alias or name
            item=QTreeWidgetItem(history,[display,category,owner,"在线" if key in panel.old else "离线",first])
            item.setData(0,Qt.UserRole,key)
            item.setToolTip(0,name+"  "+note)
        for key,(name,kind) in sorted(panel.old.items()):
            if not key.upper().startswith("USB"+chr(92)):
                continue
            info=panel.metadata.get(key,{})
            branch=tree
            for parent,title,category in info.get("parents",[]):
                if parent not in hubs:
                    hubs[parent]=QTreeWidgetItem(branch,[panel.aliases.get(parent) or title,category,""])
                    hubs[parent].setToolTip(0,parent)
                    if parent in panel.old:
                        hubs[parent].setData(0,Qt.UserRole,parent)
                branch=hubs[parent]
            if key not in hubs:
                hubs[key]=QTreeWidgetItem(branch,[panel.aliases.get(key) or name,describe(kind)[1],info.get("location","")])
            hubs[key].setData(0,Qt.UserRole,key)
            hubs[key].setToolTip(0,key)
        tree.expandAll()
    def open_item(item,*_):
        if item and item.data(0,Qt.UserRole):
            edit(panel,item.data(0,Qt.UserRole),win)
            reload()
    for widget in (tree,history):
        widget.itemDoubleClicked.connect(open_item)
    search.textChanged.connect(reload)
    tabs.currentChanged.connect(lambda i:search.setVisible(i==0))
    layout.addWidget(search)
    layout.addWidget(tabs)
    layout.addWidget(label("USB 拓扑显示当前连接快照。集线器可能位于主机内部或扩展坞中，下挂设备独立授权。","muted"))
    layout.addLayout(row(button("刷新",reload),None,button("查看档案",lambda:open_item(tabs.currentWidget().currentItem()),"primary")))
    reload()
    win.exec()
    win.deleteLater()
