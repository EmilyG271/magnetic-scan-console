"""Magnetic Scan Studio: native desktop point-and-dwell acquisition console."""
import json
import os
import sys
import threading
import time
import traceback
import csv
import uuid
from datetime import datetime
from pathlib import Path
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets as W
import pyqtgraph as pg
from core import Calibration, ScanConfig, Cancelled, axis_values
from devices import SimPrinter, SimSensor, SerialPrinter, YixiSensor
from acquisition import ScanEngine
from continuous import ContinuousEngine

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
OUTPUT = PROJECT/"magnetic_data"/"integrated_scans"
SETTINGS = ROOT/"settings.json"
COLORS = ["#00b9a0", "#5d7fff", "#f5a34d"]

STYLE = """
QMainWindow, QWidget#root, QWidget#sidebar { background: #101820; color: #d9e4ed; }
QWidget { font-family: 'Microsoft YaHei UI'; font-size: 12px; color: #d9e4ed; }
QLabel#brand { font-size: 23px; font-weight: 700; color: #f3f7fa; }
QLabel#subtitle { font-size: 11px; color: #8b9cad; }
QLabel#tag { background: #143f39; color: #68e1c2; border-radius: 10px; padding: 7px 12px; font-weight: 700; }
QLabel#notice { background: #1d2a36; color: #b4c6d5; padding: 9px 12px; border-radius: 6px; }
QGroupBox { background: #17232e; border: 1px solid #293949; border-radius: 9px; margin-top: 12px; padding: 15px 10px 9px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #a6bccd; }
QLabel#metric { font-size: 27px; font-family: 'Consolas'; font-weight: 700; }
QLabel#position { font-family: 'Consolas'; font-size: 17px; color: #e4eff7; }
QPushButton { background: #293b4b; border: 1px solid #385064; padding: 7px 12px; border-radius: 5px; font-weight: 600; }
QPushButton:hover { background: #354e61; }
QPushButton:pressed { background: #203443; }
QPushButton:disabled { background: #202a34; color: #627383; border-color: #2b3742; }
QPushButton#primary { background: #00a98f; color: #081e1a; border-color: #00ba9c; }
QPushButton#primary:hover { background: #22c8aa; }
QPushButton#primary:disabled { background: #22413f; border-color: #355552; color: #668883; }
QPushButton#stop { background: #58323a; color: #ffc1c7; border-color: #82505b; }
QPushButton#stop:disabled { background: #2b2a32; color: #766770; border-color: #39343c; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox { background: #101b25; border: 1px solid #34495a; border-radius: 4px; padding: 4px 6px; min-height: 20px; }
QLineEdit:focus, QDoubleSpinBox:focus { border-color: #00b9a0; }
QComboBox QAbstractItemView { background: #1a2936; selection-background-color: #285565; }
QCheckBox { spacing: 6px; }
QProgressBar { border: none; background: #263644; border-radius: 4px; min-height: 6px; max-height: 6px; }
QProgressBar::chunk { background: #00b9a0; border-radius: 4px; }
QTabWidget::pane { border: 1px solid #293949; background: #17232e; border-radius: 5px; }
QTabBar::tab { background: #182530; padding: 8px 16px; color: #889eaf; }
QTabBar::tab:selected { background: #223746; color: #70dfc7; border-bottom: 2px solid #00b9a0; }
QPlainTextEdit, QTableWidget { background: #131f29; border: none; gridline-color: #2a3a49; selection-background-color: #285565; }
QHeaderView::section { background: #223443; color: #a9c0d1; padding: 7px; border: none; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { width: 8px; background: #14212b; }
QScrollBar::handle:vertical { background: #3d5365; min-height: 30px; border-radius: 4px; }
QStatusBar { background: #14212b; color: #92aabb; }
QToolTip { background: #273d4b; color: #ffffff; border: 1px solid #547485; }
"""


class Task(QtCore.QThread):
    done = QtCore.Signal(object, object)
    def __init__(self, fn, parent=None): super().__init__(parent); self.fn=fn
    def run(self):
        try: self.done.emit(self.fn(), None)
        except Cancelled: self.done.emit(None, {"text":"调度已停止；请读取位置后继续", "fault":False, "cancelled":True})
        except Exception as e: self.done.emit(None, {"text":str(e), "fault":not isinstance(e,ValueError), "cancelled":False})


class Window(W.QMainWindow):
    message = QtCore.Signal(str, object)
    def __init__(self):
        super().__init__()
        self.setWindowTitle("磁场扫描控制台 · Magnetic Scan Studio")
        self.setWindowIcon(QtGui.QIcon(str(ROOT/"assets"/"icon.svg")))
        available=W.QApplication.primaryScreen().availableGeometry()
        self.resize(min(1510,available.width()-40), min(940,available.height()-60)); self.setMinimumSize(1180, 720)
        self.connected = False; self.faulted=False; self.task=None; self.engine=None
        self.printer=None; self.sensor=None; self.session_path=None
        self.connection={}; self.manual_stop=threading.Event()
        self.records=[]; self.times=[]; self.traces=[[],[],[]]; self.t0=None
        self.active_config=None; self.grid=None; self.plan=[]; self.current_xyz=None
        self.trajectory=[]; self.trajectory_stream=None; self.trajectory_writer=None; self.trajectory_path=None
        self.monitor_stream=None; self.monitor_writer=None; self.monitor_path=None
        self.message.connect(self.handle_event)
        self.build()
        self.load_settings()
        self.preview(silent=True)
        self.update_controls()
        self.monitor_timer=QtCore.QTimer(self)
        self.monitor_timer.setInterval(1000)
        self.monitor_timer.timeout.connect(self.refresh_readings)
        self.monitor_timer.start()
        self.log("界面已就绪。默认模拟模式；没有打开串口、搜索蓝牙或连接设备。")

    def box(self, title, parent_layout):
        box=W.QGroupBox(title); layout=W.QVBoxLayout(box); layout.setSpacing(7)
        parent_layout.addWidget(box)
        return box, layout

    def button(self, text, fn, name=None):
        b=W.QPushButton(text)
        if name: b.setObjectName(name)
        b.clicked.connect(fn)
        return b

    def spin(self, value, low=-1000, high=1000, decimals=2):
        s=W.QDoubleSpinBox(); s.setDecimals(decimals); s.setRange(low,high); s.setValue(value)
        s.setKeyboardTracking(False); return s

    def build(self):
        root=W.QWidget(); root.setObjectName("root"); self.setCentralWidget(root)
        outer=W.QVBoxLayout(root); outer.setContentsMargins(20,16,20,12); outer.setSpacing(12)
        top=W.QHBoxLayout()
        logo=W.QLabel("◈"); logo.setStyleSheet("color:#00c7a5;font-size:39px;"); top.addWidget(logo)
        names=W.QVBoxLayout(); brand=W.QLabel("磁场扫描控制台"); brand.setObjectName("brand")
        names.addWidget(brand); sub=W.QLabel("MAGNETIC SCAN STUDIO   /   位置 · 采样 · 可视化"); sub.setObjectName("subtitle"); names.addWidget(sub)
        top.addLayout(names); top.addStretch()
        self.mode_tag=W.QLabel("SIMULATION / 模拟"); self.mode_tag.setObjectName("tag"); top.addWidget(self.mode_tag)
        self.folder_btn=self.button("打开数据目录 ↗", self.open_output); top.addWidget(self.folder_btn); outer.addLayout(top)
        self.notice=W.QLabel("模拟数据仅用于演示  ·  定点同步：到位 → 稳定 → 采样 → 保存  ·  未连接任何实际设备")
        self.notice.setObjectName("notice"); self.notice.setWordWrap(True); outer.addWidget(self.notice)
        body=W.QHBoxLayout(); body.setSpacing(14); outer.addLayout(body,1)
        scroll=W.QScrollArea(); scroll.setWidgetResizable(True); scroll.setMinimumWidth(312); scroll.setMaximumWidth(340)
        side=W.QWidget(); side.setObjectName("sidebar"); sl=W.QVBoxLayout(side); sl.setContentsMargins(0,0,8,0); sl.setSpacing(9); scroll.setWidget(side); body.addWidget(scroll)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.connection_box, layout=self.box("01  设备与连接", sl)
        self.mode=W.QComboBox(); self.mode.addItems(["模拟演示 · 不访问设备", "实际设备 · 串口 + YXLab SDK"])
        self.mode.currentIndexChanged.connect(self.mode_changed); layout.addWidget(self.mode)
        form=W.QFormLayout(); form.setSpacing(6)
        self.port=W.QComboBox(); self.port.setEditable(True); self.port.setPlaceholderText("打印机 COM 端口")
        self.baud=W.QComboBox(); self.baud.addItems(["250000","115200","57600"])
        form.addRow("移动台", self.port); form.addRow("波特率",self.baud)
        self.sensor_ports=[]
        for i,n in enumerate((153,154,155)):
            cb=W.QComboBox(); cb.setEditable(True); cb.setPlaceholderText("留空自动连蓝牙")
            cb.setToolTip(f"三个探头栏都留空时自动搜索 YSC-4201-100-{n}；使用串口时请填写实际 COM 号")
            self.sensor_ports.append(cb); form.addRow(f"探头 {i+1} · {n}",cb)
        layout.addLayout(form)
        self.refresh_btn=self.button("列出本机串口（不连接）",self.refresh_ports); layout.addWidget(self.refresh_btn)
        self.printer_only=W.QCheckBox("仅连接移动台（暂不连接探头）"); layout.addWidget(self.printer_only)
        self.sdk=W.QLineEdit(r"C:\Program Files (x86)\Yixi\YXLab"); self.sdk.setToolTip("现有 YXLab 安装目录；不复制厂商 DLL")
        layout.addWidget(self.sdk)
        self.connect_btn=self.button("进入模拟",self.connect_devices,"primary"); layout.addWidget(self.connect_btn)
        self.sensor_connect_btn=self.button("连接 / 重试三只蓝牙探头",self.connect_sensors)
        layout.addWidget(self.sensor_connect_btn)
        self.connection_status=W.QLabel("● 未连接"); self.connection_status.setWordWrap(True); layout.addWidget(self.connection_status)
        self.monitor_check=W.QCheckBox("实时读数并记录位置（约每秒刷新）")
        self.monitor_check.setChecked(True); layout.addWidget(self.monitor_check)
        self.monitor_status=W.QLabel("等待连接探头")
        self.monitor_status.setWordWrap(True); layout.addWidget(self.monitor_status)

        self.motion_box,layout=self.box("02  移动与参考坐标",sl)
        self.position_label=W.QLabel("X —    Y —    Z —"); self.position_label.setObjectName("position"); layout.addWidget(self.position_label)
        label=W.QLabel("最近查询的逻辑坐标 mm；无编码器反馈，非运动中实际位置")
        label.setObjectName("subtitle"); label.setWordWrap(True); layout.addWidget(label)
        self.bounds_btn=self.button("安全范围 / 位置容差…",self.bounds_dialog); layout.addWidget(self.bounds_btn)
        self.bounds={"X":[0.,100.],"Y":[0.,100.],"Z":[0.,50.]}; self.tolerance=.15
        self.reference=W.QCheckBox("已核实原点、范围及相对运动关系")
        self.reference.setToolTip("实机每次连接后重新确认；请先按实验装置实际坐标核实。默认边界仅是示例。")
        self.reference.stateChanged.connect(self.update_controls); layout.addWidget(self.reference)
        row=W.QHBoxLayout(); row.addWidget(W.QLabel("点动步长 mm")); self.jog_step=self.spin(1,.01,20); row.addWidget(self.jog_step); layout.addLayout(row)
        grid=W.QGridLayout(); self.jog_buttons=[]
        for index,axis in enumerate("XYZ"):
            for col,sign in enumerate((-1,1)):
                b=self.button(f"{axis} {'−' if sign<0 else '+'}",lambda _checked=False,a=axis,s=sign:self.jog(a,s))
                self.jog_buttons.append(b); grid.addWidget(b,index,col)
        layout.addLayout(grid)
        row=W.QHBoxLayout(); self.query_btn=self.button("读取位置",self.query_position); row.addWidget(self.query_btn)
        self.home_btn=self.button("单轴回零…",self.home); row.addWidget(self.home_btn); layout.addLayout(row)

        self.scan_box,layout=self.box("03  扫描路径 · 蛇形",sl)
        self.plane=W.QComboBox(); self.plane.addItems(["XY 平面 · 固定 Z", "XZ 平面 · 固定 Y"])
        self.plane.currentIndexChanged.connect(self.axes_changed); layout.addWidget(self.plane)
        self.scan_form=W.QFormLayout(); self.scan_form.setSpacing(6)
        self.ranges=[]; self.range_axis_labels=[]
        coordinate_hint=W.QLabel("坐标 mm：起点  /  终点  /  步长"); coordinate_hint.setObjectName("subtitle"); layout.addWidget(coordinate_hint)
        for label,values in (("X 起 / 终 / 步",(50,90,2)),("Y 起 / 终 / 步",(50,70,2))):
            widget=W.QWidget(); r=W.QHBoxLayout(widget); r.setContentsMargins(0,0,0,0); r.setSpacing(3)
            axis_label=W.QLabel("X" if not self.ranges else "Y"); axis_label.setFixedWidth(16); r.addWidget(axis_label); self.range_axis_labels.append(axis_label)
            spins=[self.spin(v) for v in values]
            for s,tip in zip(spins,("起点 mm","终点 mm","步长 mm")):
                s.setMinimumWidth(60); s.setToolTip(tip); r.addWidget(s)
            self.ranges.append(spins); self.scan_form.addRow(widget)
        self.fixed=self.spin(20); self.scan_form.addRow("固定 Z / mm",self.fixed)
        self.feed=self.spin(300,1,3000,0); self.scan_form.addRow("速度 mm/min",self.feed)
        self.settle=W.QSpinBox(); self.settle.setRange(0,60000); self.settle.setValue(500); self.settle.setSuffix(" ms")
        self.scan_form.addRow("到位稳定时间",self.settle)
        self.samples=W.QSpinBox(); self.samples.setRange(1,1000); self.samples.setValue(5); self.scan_form.addRow("每点读数次数",self.samples)
        self.interval=W.QSpinBox(); self.interval.setRange(10,60000); self.interval.setValue(50); self.interval.setSuffix(" ms")
        self.scan_form.addRow("两次读数间等待",self.interval); layout.addLayout(self.scan_form)
        self.preview_btn=self.button("预览路径 / 保存设置",self.preview); layout.addWidget(self.preview_btn)
        self.plan_info=W.QLabel("—"); self.plan_info.setWordWrap(True); layout.addWidget(self.plan_info)
        self.cal_btn=self.button("通道名称 / 磁场标定…",self.calibration_dialog); layout.addWidget(self.cal_btn)
        self.calibration=Calibration()
        note=W.QLabel("XY：Y 轴移动底板。试样固定在桌面时，请先核对相对扫描方向。")
        note.setWordWrap(True); note.setStyleSheet("color:#e7b476;font-size:11px;"); layout.addWidget(note)
        sl.addStretch()
        self.sidebar_tabs=W.QTabWidget()
        for group,title in ((self.connection_box,"设备"),(self.motion_box,"移动"),(self.scan_box,"扫描")):
            sl.removeWidget(group)
            page=W.QWidget(); page.setObjectName("sidebar"); page_layout=W.QVBoxLayout(page)
            page_layout.setContentsMargins(3,4,3,4); page_layout.addWidget(group); page_layout.addStretch()
            self.sidebar_tabs.addTab(page,title)
        sl.insertWidget(0,self.sidebar_tabs,1)

        main=W.QVBoxLayout(); main.setSpacing(10); body.addLayout(main,1)
        cards=W.QHBoxLayout(); self.metrics=[]; self.metric_titles=[]
        for i in range(3):
            b=W.QGroupBox(f"通道 {i+1} · 原始电压"); l=W.QVBoxLayout(b)
            v=W.QLabel("—"); v.setObjectName("metric"); v.setStyleSheet(f"color:{COLORS[i]};"); l.addWidget(v)
            subtitle=W.QLabel("等待读数  /  V"); subtitle.setObjectName("subtitle"); l.addWidget(subtitle)
            cards.addWidget(b); self.metrics.append((v,subtitle)); self.metric_titles.append(b)
        main.addLayout(cards)
        self.tabs=W.QTabWidget(); main.addWidget(self.tabs,1)
        visual=W.QWidget(); vl=W.QVBoxLayout(visual); vl.setContentsMargins(12,10,12,10)
        row=W.QHBoxLayout(); title=W.QLabel("空间分布 / 扫描路径"); title.setStyleSheet("font-size:14px;font-weight:600;"); row.addWidget(title); row.addStretch()
        self.channel=W.QComboBox(); self.channel.addItems(["通道 1","通道 2","通道 3"]); self.channel.setCurrentIndex(2)
        self.channel.currentIndexChanged.connect(self.refresh_heatmap); row.addWidget(self.channel)
        self.path_toggle=W.QCheckBox("显示规划路径"); self.path_toggle.setChecked(True); self.path_toggle.toggled.connect(lambda v:self.path_line.setVisible(v)); row.addWidget(self.path_toggle); vl.addLayout(row)
        pg.setConfigOptions(antialias=True, background="#14212b", foreground="#95aaba", imageAxisOrder="row-major")
        self.graphics=pg.GraphicsLayoutWidget(); self.map_plot=self.graphics.addPlot()
        self.graphics.setMinimumHeight(160)
        self.map_plot.setLabel("bottom","X",units="mm"); self.map_plot.setLabel("left","Y",units="mm")
        self.map_plot.showGrid(x=True,y=True,alpha=.14); self.map_plot.setAspectLocked(False)
        self.aspect_toggle=W.QCheckBox("坐标等比例"); self.aspect_toggle.toggled.connect(self.toggle_aspect); row.addWidget(self.aspect_toggle)
        self.image=pg.ImageItem(axisOrder="row-major"); self.map_plot.addItem(self.image)
        self.cmap=pg.colormap.get("viridis")
        self.image.setLookupTable(self.cmap.getLookupTable())
        self.colorbar=pg.ColorBarItem(values=(0,2), colorMap=self.cmap, label="V", interactive=False)
        self.colorbar.setImageItem(self.image,insert_in=self.map_plot)
        self.path_line=self.map_plot.plot(pen=pg.mkPen("#7597ac",width=1,style=QtCore.Qt.PenStyle.DotLine))
        self.marker=pg.ScatterPlotItem(size=13,pen=pg.mkPen("#ffffff",width=2),brush="#00b9a0",symbol="o"); self.map_plot.addItem(self.marker)
        vl.addWidget(self.graphics,3)
        row=W.QHBoxLayout(); self.map_caption=W.QLabel("空白网格表示尚未采集；色标随已完成点更新")
        self.map_caption.setObjectName("subtitle"); row.addWidget(self.map_caption); row.addStretch()
        self.png_btn=self.button("保存分布图 PNG",self.save_png); row.addWidget(self.png_btn); vl.addLayout(row)
        self.trace_plot=pg.PlotWidget(); self.trace_plot.setMinimumHeight(100)
        self.trace_plot.setLabel("bottom","已运行时间",units="s"); self.trace_plot.setLabel("left","读数",units="V")
        self.trace_plot.showGrid(x=True,y=True,alpha=.16); self.trace_plot.addLegend(offset=(10,8))
        self.curves=[self.trace_plot.plot(pen=pg.mkPen(c,width=1.8),name=f"CH {i+1}") for i,c in enumerate(COLORS)]
        vl.addWidget(self.trace_plot,2); self.tabs.addTab(visual,"实时可视化")
        self.table=W.QTableWidget(0,9); self.table.setHorizontalHeaderLabels(["点号","X / mm","Y / mm","Z / mm","通道 1","通道 2","通道 3","样本数","单位"])
        self.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers); self.table.setAlternatingRowColors(False)
        self.tabs.addTab(self.table,"采集数据")
        self.logs=W.QPlainTextEdit(); self.logs.setReadOnly(True); self.logs.document().setMaximumBlockCount(2000)
        self.logs.setStyleSheet("font-family:Consolas,'Microsoft YaHei UI';font-size:11px;"); self.tabs.addTab(self.logs,"运行日志")
        trajectory_page=W.QWidget(); trajectory_layout=W.QVBoxLayout(trajectory_page)
        self.trajectory_status=W.QLabel("等待主板位置回报 · Count 为计步估计，无编码器反馈")
        self.trajectory_status.setWordWrap(True); trajectory_layout.addWidget(self.trajectory_status)
        self.trajectory_graph=pg.GraphicsLayoutWidget()
        self.trajectory_vertical_index=1
        self.motion_xy=self.trajectory_graph.addPlot(title="移动轨迹 · XY 投影")
        self.motion_xy.setLabel("bottom","X",units="mm"); self.motion_xy.setLabel("left","Y",units="mm")
        self.motion_xy.showGrid(x=True,y=True,alpha=.2); self.motion_xy.addLegend()
        self.motion_path=self.motion_xy.plot(pen=pg.mkPen("#00b9a0",width=2),symbol="o",symbolSize=4,name="计步估计 / 模拟")
        self.motion_target=self.motion_xy.plot(pen=pg.mkPen("#f5a34d",style=QtCore.Qt.PenStyle.DashLine),name="逻辑 / 目标")
        self.trajectory_graph.nextRow()
        self.motion_time=self.trajectory_graph.addPlot(title="位置随时间变化")
        self.motion_time.setLabel("bottom","遥测时间",units="s"); self.motion_time.setLabel("left","计步估计位置",units="mm")
        self.motion_time.showGrid(x=True,y=True,alpha=.2); self.motion_time.addLegend()
        self.position_curves=[self.motion_time.plot(pen=pg.mkPen(c,width=2),name=a) for c,a in zip(COLORS,"XYZ")]
        trajectory_layout.addWidget(self.trajectory_graph,1)
        self.trajectory_tab=self.tabs.addTab(trajectory_page,"移动轨迹")
        panel=W.QGroupBox(); controls=W.QVBoxLayout(panel)
        status=W.QHBoxLayout(); self.stage=W.QLabel("待命 · 先进入模拟或连接设备"); self.stage.setStyleSheet("font-weight:600;font-size:14px;")
        self.stage.setWordWrap(True)
        status.addWidget(self.stage,1)
        self.live_position=W.QLabel("XYZ（逻辑） — / — / — mm"); self.live_position.setStyleSheet("font-family:Consolas,'Microsoft YaHei UI';color:#9fb8cb;")
        self.live_position.setToolTip("最近一次查询的固件逻辑坐标；无编码器反馈，不代表运动中的实测位置")
        status.addWidget(self.live_position); status.addSpacing(12)
        self.progress_text=W.QLabel("0 / 0 点"); status.addWidget(self.progress_text); controls.addLayout(status)
        self.progress=W.QProgressBar(); self.progress.setTextVisible(False); self.progress.setValue(0); controls.addWidget(self.progress)
        buttons=W.QHBoxLayout(); self.start_btn=self.button("▶  开始扫描",self.start_scan,"primary"); buttons.addWidget(self.start_btn)
        self.pause_btn=self.button("Ⅱ  点间暂停",self.pause_scan); buttons.addWidget(self.pause_btn)
        self.single_btn=self.button("定点采集",self.single_point); buttons.addWidget(self.single_btn)
        buttons.addStretch(); self.stop_btn=self.button("■  停止调度",self.stop_scan,"stop"); buttons.addWidget(self.stop_btn); controls.addLayout(buttons)
        hint=W.QLabel("停止调度后，已下发的运动可能继续；实际紧急情况请使用硬件断电/急停。此处不是硬件急停。")
        hint.setWordWrap(True); hint.setStyleSheet("color:#bd97a0;font-size:11px;"); controls.addWidget(hint); main.addWidget(panel)
        self.statusBar().showMessage("文件自动保存至 magnetic_data / integrated_scans；不会自动连接设备")

    def log(self, text):
        self.logs.appendPlainText(time.strftime("%H:%M:%S")+"  "+str(text))

    def warning(self, text):
        self.log(text); W.QMessageBox.warning(self,"操作未执行",str(text))

    def config(self):
        a=[s.value() for s in self.ranges[0]]; b=[s.value() for s in self.ranges[1]]
        return ScanConfig(plane="XY" if self.plane.currentIndex()==0 else "XZ", a_start=a[0],a_end=a[1],a_step=a[2],
            b_start=b[0],b_end=b[1],b_step=b[2], fixed=self.fixed.value(),feed=self.feed.value(),
            settle_ms=self.settle.value(), samples=self.samples.value(),interval_ms=self.interval.value(),
            bounds={k:list(v) for k,v in self.bounds.items()}, tolerance=self.tolerance, simulation=self.mode.currentIndex()==0,
            calibration=Calibration(**self.calibration.__dict__))

    def save_settings(self):
        data={"config":self.config().to_dict(),"printer_port":self.port.currentText(),"baud":self.baud.currentText(),
            "sensor_ports":[s.currentText() for s in self.sensor_ports],"sdk_dir":self.sdk.text()}
        # Hardware mode and reference confirmation are deliberately never persisted.
        temporary=SETTINGS.with_suffix(".json.tmp"); temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8"); temporary.replace(SETTINGS)

    def load_settings(self):
        if not SETTINGS.is_file(): return
        try:
            data=json.loads(SETTINGS.read_text(encoding="utf-8")); c=ScanConfig.from_dict(data["config"]); c.points()
            self.bounds=c.bounds; self.tolerance=c.tolerance; self.calibration=c.calibration
            self.plane.setCurrentIndex(0 if c.plane=="XY" else 1)
            for spins,values in zip(self.ranges,((c.a_start,c.a_end,c.a_step),(c.b_start,c.b_end,c.b_step))):
                for spin,value in zip(spins,values): spin.setValue(value)
            self.fixed.setValue(c.fixed); self.feed.setValue(c.feed); self.settle.setValue(c.settle_ms); self.samples.setValue(c.samples); self.interval.setValue(c.interval_ms)
            self.port.setCurrentText(data.get("printer_port","")); self.baud.setCurrentText(data.get("baud","250000")); self.sdk.setText(data.get("sdk_dir",self.sdk.text()))
            for s,v in zip(self.sensor_ports,data.get("sensor_ports",[])): s.setCurrentText(v)
        except Exception as e: self.log("设置文件读取失败，使用默认值："+str(e))

    def axes_changed(self):
        if not hasattr(self,"scan_form"): return
        axis="Y" if self.plane.currentIndex()==0 else "Z"
        self.range_axis_labels[1].setText(axis)
        self.scan_form.labelForField(self.fixed).setText("固定 "+("Z" if axis=="Y" else "Y")+" / mm")

    def mode_changed(self):
        if self.connected or self.task: return
        real=self.mode.currentIndex()==1
        self.reference.setChecked(False)
        self.mode_tag.setText("HARDWARE / 待验证" if real else "SIMULATION / 模拟")
        self.mode_tag.setStyleSheet("background:#503d23;color:#f3cb8e;" if real else "")
        self.notice.setText("实际设备模式 · 退出 YXLab，断开 Repetier-Host。三个探头栏留空可自动连接蓝牙。" if real else
            "模拟数据仅用于演示  ·  定点同步：到位 → 稳定 → 采样 → 保存  ·  未连接任何实际设备")
        self.connect_btn.setText("连接实际设备" if real else "进入模拟")
        self.update_controls()

    def refresh_ports(self):
        from serial.tools import list_ports
        ports=list(list_ports.comports())
        for cb in [self.port]+self.sensor_ports:
            saved=cb.currentText(); cb.clear(); cb.addItems([p.device for p in ports]); cb.setCurrentText(saved)
        self.log("只枚举本机串口，未打开端口："+", ".join(f"{p.device} {p.description}" for p in ports))

    def update_controls(self, *_):
        if not hasattr(self,"start_btn"): return
        busy=self.task is not None; real=self.mode.currentIndex()==1
        ready=self.connected and not self.faulted and not busy and (not real or self.reference.isChecked())
        self.mode.setEnabled(not self.connected and not busy)
        for w in [self.port,self.baud,self.sdk,self.refresh_btn,self.printer_only]+self.sensor_ports: w.setEnabled(real and not self.connected and not busy)
        self.connect_btn.setEnabled(not busy); self.connect_btn.setText("断开设备" if self.connected else ("连接实际设备" if real else "进入模拟"))
        self.reference.setEnabled(real and self.connected and not busy and not self.faulted)
        self.bounds_btn.setEnabled(not busy); self.jog_step.setEnabled(not busy)
        for w in self.jog_buttons: w.setEnabled(self.connected and not self.faulted and not busy)
        self.start_btn.setEnabled(ready and self.sensor is not None)
        self.single_btn.setEnabled(self.connected and not self.faulted and not busy and self.sensor is not None)
        self.query_btn.setEnabled(self.connected and not busy and not self.faulted)
        self.home_btn.setEnabled(self.connected and not busy and not self.faulted)
        self.scan_box.setEnabled(not busy)
        self.pause_btn.setEnabled(busy and self.engine is not None and not self.engine.stop.is_set())
        self.stop_btn.setEnabled(busy and self.connected)
        self.monitor_check.setEnabled(self.connected and self.sensor is not None and not self.faulted)
        self.sensor_connect_btn.setEnabled(real and self.connected and not busy)

    def run_task(self, fn, done, kind="operation"):
        if self.task: return
        thread=Task(fn,self); self.task=thread; self.task_kind=kind
        def result(value,error):
            if error:
                if error["fault"] and self.mode.currentIndex()==1 and self.connected:
                    self.faulted=True; self.reference.setChecked(False)
                self.stage.setText("调度已停止 · 请读取位置" if error["cancelled"] else "操作未完成 · 停止调度")
                if error["cancelled"]: self.log(error["text"])
                else: self.warning(error["text"])
            else: done(value)
        thread.done.connect(result)
        def finished():
            self.task=None; self.engine=None; self.update_controls(); thread.deleteLater()
        thread.finished.connect(finished); self.update_controls(); thread.start()

    def connect_devices(self):
        if self.connected:
            def disconnect():
                if self.sensor: self.sensor.close()
                self.printer.close()
            def done(_):
                self.connected=False; self.faulted=False; self.reference.setChecked(False)
                self.printer=None; self.sensor=None; self.connection_status.setText("● 未连接")
                self.close_monitor_log()
                self.monitor_status.setText("设备已断开")
                for value, caption in self.metrics:
                    if caption.text().endswith("连接时读数"):
                        value.setText("—")
                        caption.setText("等待读数")
                self.stage.setText("设备已断开"); self.log("已断开；未发送回零、停机或释放电机命令。")
            self.run_task(disconnect,done,"disconnect"); return
        try:
            c=self.config(); c.validate()
            ports=[s.currentText().strip().upper() for s in self.sensor_ports]
            port=self.port.currentText().strip().upper()
            if not c.simulation and not self.printer_only.isChecked() and port in ports: raise ValueError("打印机和探头不能使用同一 COM 端口")
            self.save_settings()
        except Exception as e: self.warning(e); return
        self.connection={"printer_port":port,"baud":int(self.baud.currentText()),"sensor_ports":ports,"sdk_dir":self.sdk.text(),
            "sensor_order":["CH1","CH2","CH3"]}
        self.printer=SimPrinter() if c.simulation else SerialPrinter(port,int(self.baud.currentText()),lambda s:self.message.emit("log",s))
        self.printer.on_position=lambda data:self.message.emit("telemetry",data)
        self.sensor=SimSensor() if c.simulation else (None if self.printer_only.isChecked() else YixiSensor(ports,self.sdk.text(),lambda s:self.message.emit("log",s)))
        def connect():
            try:
                printer_status = self.printer.connect()
                sensor_status = self.sensor.connect() if self.sensor else "移动台已连接"
                voltages = self.sensor.read(None)[0] if not c.simulation and self.sensor else None
                return printer_status, sensor_status, self.printer.position(), voltages
            except Exception:
                if self.sensor: self.sensor.close()
                self.printer.close(); raise
        def done(result):
            self.connected=True; self.faulted=False; self.reference.setChecked(False)
            if self.sensor is not None and getattr(self.sensor,'device_info',None):
                self.connection['sensor_initialization']=self.sensor.device_info
            self.preview(silent=True)
            status = "模拟设备已就绪" if c.simulation else (
                "移动台与三路探头已连接" if result[3] is not None else "移动台已连接")
            self.connection_status.setText("● " + status)
            self.stage.setText(status)
            self.mode_tag.setText("SIMULATION / 模拟" if c.simulation else "HARDWARE / 已连接")
            if result[3] is not None:
                self.show_sample_values(c, c.calibration.convert(result[3]), "连接时读数")
            elif not c.simulation:
                for value, caption in self.metrics:
                    value.setText("—")
                    caption.setText("探头未连接")
            self.sidebar_tabs.setCurrentIndex(2 if c.simulation else 1)
            if not c.simulation and self.sensor is None: self.tabs.setCurrentIndex(self.trajectory_tab)
            self.handle_event("position",result[2]); self.log(result[0]); self.log(result[1])
        self.stage.setText("正在进入模拟…" if c.simulation else "连接设备中 · 不执行运动")
        self.run_task(connect,done,"connect")

    def connect_sensors(self):
        """Reconnect acquisition while retaining the printer port and coordinates."""
        if self.mode.currentIndex()!=1 or not self.connected or self.task is not None:
            return
        candidate=YixiSensor([field.currentText().strip().upper() for field in self.sensor_ports],
                             self.sdk.text(),lambda text:self.message.emit('log',text))
        previous=self.sensor
        self.monitor_check.setChecked(False)
        def connect():
            xyz=self.printer.position()
            if previous: previous.close()
            try:
                status=candidate.connect()
                readings=[]
                for _ in range(3): readings.append(candidate.read(xyz)[0])
                return xyz,status,readings[-1],None
            except Exception as error:
                candidate.close()
                return xyz,None,None,str(error)
        def done(result):
            xyz,status,volts,error=result
            self.sensor=None if error else candidate
            self.faulted=False  # Printer position was verified in the same worker.
            self.handle_event('position',xyz)
            if error:
                self.connection_status.setText('● 移动台已连接 · 探头连接失败')
                self.stage.setText('蓝牙未就绪 · 移动台端口保留')
                self.log(error)
            else:
                self.printer_only.setChecked(False)
                if getattr(candidate,'device_info',None):
                    self.connection['sensor_initialization']=candidate.device_info
                self.connection_status.setText('● 移动台与三路探头已连接')
                self.stage.setText('三路探头已验证连续读数 · 等待扫描指令')
                config=self.config()
                self.show_sample_values(config,config.calibration.convert(volts),'重连验证')
                self.log(status)
                self.monitor_check.setChecked(True)
        self.stage.setText('正在重连探头 · 不移动、不重新打开打印机串口')
        self.run_task(connect,done,'connect_sensors')

    def refresh_readings(self):
        if (not self.connected or self.faulted or self.task is not None
                or self.sensor is None or not self.monitor_check.isChecked()):
            return
        config=self.config()
        def read():
            xyz=self.printer.position()
            volts,timing=self.sensor.read(xyz)
            return xyz,volts,timing
        def display(result):
            xyz,volts,timing=result
            values=config.calibration.convert(volts)
            self.active_config=config
            self.trace_plot.setLabel("left","读数",units=config.calibration.unit)
            self.handle_event("position",xyz)
            self.handle_event("sample",{"values":values,"time":timing["response_end"]})
            timestamp=datetime.now().astimezone().isoformat(timespec="milliseconds")
            self.monitor_status.setText("最近读数 "+timestamp[11:19]+" · "+config.calibration.unit)
            if not config.simulation:
                if self.monitor_stream is None:
                    folder=OUTPUT.parent/"live_readings"; folder.mkdir(parents=True,exist_ok=True)
                    self.monitor_path=folder/(datetime.now().strftime("%Y%m%d_%H%M%S_")+uuid.uuid4().hex[:6]+".csv")
                    self.monitor_stream=self.monitor_path.open("w",newline="",encoding="utf-8-sig")
                    self.monitor_writer=csv.writer(self.monitor_stream)
                    self.monitor_writer.writerow(["received_at","logical_x_mm","logical_y_mm","logical_z_mm",
                        "ch1_V","ch2_V","ch3_V","display1","display2","display3","unit","calibration_json","timing_json","connection_json"])
                    self.log("实时读数保存至："+str(self.monitor_path))
                self.monitor_writer.writerow([timestamp,*xyz,*volts,*values,config.calibration.unit,
                    json.dumps(config.calibration.__dict__,ensure_ascii=False),json.dumps(timing),
                    json.dumps(self.connection,ensure_ascii=False)])
                self.monitor_stream.flush()
        self.run_task(read,display,"live_reading")

    def close_monitor_log(self):
        if self.monitor_stream:
            self.monitor_stream.close()
        self.monitor_stream=None; self.monitor_writer=None

    def preview(self, checked=False, silent=False):
        try:
            if getattr(self,'prepared_scan_points',None) is not None:
                return self.preview_prepared()
            c=self.config(); points=c.points()
            self.active_config=c; self.plan=points
            na=len(axis_values(c.a_start,c.a_end,c.a_step)); nb=len(axis_values(c.b_start,c.b_end,c.b_step))
            self.grid=np.full((nb,na,3),np.nan)
            coords=[(p["xyz"][0],p["xyz"][1 if c.plane=="XY" else 2]) for p in points]
            self.path_line.setData([p[0] for p in coords],[p[1] for p in coords]); self.marker.clear()
            self.map_plot.setLabel("left",c.plane[1],units="mm")
            self.image.setRect(QtCore.QRectF(c.a_start-c.a_step/2,c.b_start-c.b_step/2,na*c.a_step,nb*c.b_step))
            self.map_plot.setRange(xRange=(c.a_start-c.a_step,c.a_end+c.a_step),yRange=(c.b_start-c.b_step,c.b_end+c.b_step),padding=.03)
            self.refresh_heatmap()
            self.reset_readings(c, len(points))
            # Distance estimate includes scan legs only, not travel to the first point.
            import math
            distance=sum(math.dist(a["xyz"],b["xyz"]) for a,b in zip(points,points[1:]))
            secs=distance/c.feed*60+len(points)*(c.settle_ms/1000+(c.samples-1)*c.interval_ms/1000)
            self.plan_info.setText(f"{na} × {nb} = {len(points)} 点 · 蛇形\n实机下限估算 ≥ {secs/60:.1f} 分钟（另加首段、加减速和通信）"+
                ("\n模拟演示加速运行，不代表实机耗时。" if c.simulation else ""))
            self.save_settings()
            if not silent: self.log(f"路径已预览：{c.plane}，{len(points)} 点，单位 {c.calibration.unit}。设置已保存。")
            return points
        except Exception as e:
            if not silent: self.warning(e)
            else: self.log("默认路径预览失败："+str(e))
            return None

    def preview_prepared(self):
        c=self.config()
        if c.to_dict()!=self.prepared_scan_config:
            raise ValueError('分区扫描参数已改变，请重新准备路径后开始')
        points=self.prepared_scan_points
        for point in points: c.check_position(point['xyz'])
        self.active_config=c; self.plan=points; self.grid=None
        self.image.clear(); self.marker.clear()
        self.path_line.setData([p['xyz'][0] for p in points],[p['xyz'][2] for p in points])
        self.map_plot.setLabel('left','Z',units='mm')
        self.map_plot.setRange(xRange=(c.a_start,c.a_end),yRange=(c.b_start,c.b_end),padding=.03)
        self.map_caption.setText('分区步长 XZ 路径 · 电压及精确位置见采集数据表')
        self.reset_readings(c,len(points))
        cap=self.connection.get('max_duration_s')
        self.plan_info.setText(f'分区步长 · {len(points)} 点 · 蛇形 · {c.feed:g} mm/min'+
            (f'\n{cap/60:g} 分钟后停止派发新点；保留已采数据' if cap else ''))
        if self.connection.get('continuous_motion'):
            self.map_caption.setText('整行连续移动采样 · 原始电压与计步时间记录分别保存 · 空间配准未标定')
            self.plan_info.setText(f'连续 XZ 扫描 · {len({p["row"] for p in points})} 行 · 每行 {c.a_end-c.a_start:g} mm · {c.feed:g} mm/min\nX 不按网格停车；Z 保留分区行距')
        return points

    def refresh_heatmap(self,*_):
        if self.grid is None: return
        i=self.channel.currentIndex(); arr=self.grid[:,:,i]
        values=arr[np.isfinite(arr)]
        lo,hi=(float(values.min()),float(values.max())) if values.size else (0.,2.)
        if hi-lo < 1e-7: lo-=.001; hi+=.001
        self.image.setImage(arr,autoLevels=False,levels=(lo,hi))
        c=self.active_config
        na,nb=arr.shape[1],arr.shape[0]
        self.image.setRect(QtCore.QRectF(c.a_start-c.a_step/2,c.b_start-c.b_step/2,na*c.a_step,nb*c.b_step))
        self.colorbar.setLevels((lo,hi)); self.colorbar.axis.setLabel(c.calibration.unit)
        self.map_caption.setText(f"{c.calibration.labels[i]} / {c.calibration.unit}   ·   空白为未采集   ·   "+("模拟数据" if c.simulation else "实机采集"))

    def toggle_aspect(self,enabled):
        self.map_plot.setAspectLocked(enabled)
        if self.active_config:
            c=self.active_config
            self.map_plot.setRange(xRange=(c.a_start-c.a_step,c.a_end+c.a_step),yRange=(c.b_start-c.b_step,c.b_end+c.b_step),padding=.03)

    def start_scan(self):
        points=self.preview()
        if points is None: return
        self.start_engine(points,True)

    def start_engine(self,points,move):
        if not self.connected or self.faulted: return
        if self.mode.currentIndex()==1 and not self.reference.isChecked(): self.warning("请先核实原点、安全范围和相对运动关系"); return
        c=self.config(); self.active_config=c
        continuous=self.connection.get('continuous_motion',False)
        engine_class=ContinuousEngine if continuous else ScanEngine
        if continuous and c.calibration.enabled:
            self.warning('连续模式当前只记录原始电压，请关闭磁场标定'); return
        self.engine=engine_class(self.printer,self.sensor,c,OUTPUT,dict(self.connection,reference_confirmed=self.reference.isChecked()),self.message.emit)
        self.pause_btn.setText("Ⅱ  行间暂停" if continuous else "Ⅱ  点间暂停")
        def done(_): pass
        self.run_task(lambda:self.engine.run(points,move),done,"scan")

    def single_point(self):
        # Query position in the same worker that starts acquisition; no overlapping IO.
        if not self.connected or self.faulted or self.task is not None or self.sensor is None: return
        try: c=self.config(); c.validate()
        except Exception as e: self.warning(e); return
        self.active_config=c
        if self.grid is not None:
            self.grid=None
            self.image.clear()
        self.path_line.clear()
        self.map_caption.setText("定点采集 · 读数和位置见「采集数据」")
        self.reset_readings(c, 1)
        self.engine=ScanEngine(self.printer,self.sensor,c,OUTPUT,dict(self.connection,reference_confirmed=self.reference.isChecked()),self.message.emit)
        self.pause_btn.setText("Ⅱ  点间暂停")
        def collect():
            xyz=self.printer.position(); c.check_position(xyz)
            return self.engine.run([dict(id=1,row=-1,col=-1,xyz=xyz)],move=False)
        self.run_task(collect,lambda _:None,"scan")

    def reset_readings(self, config, total):
        self.records=[]; self.table.setRowCount(0); self.times=[]; self.traces=[[],[],[]]; self.t0=None
        for curve in self.curves:
            curve.clear()
        self.show_sample_values(config, [None]*3, "等待读数")
        self.trace_plot.setLabel("left","读数",units=config.calibration.unit)
        self.progress.setValue(0); self.progress_text.setText(f"0 / {total} 点")

    def show_sample_values(self, config, values, source):
        calibration = config.calibration
        for i, value in enumerate(values):
            self.metric_titles[i].setTitle(calibration.labels[i] + (" · 标定磁场" if calibration.enabled else " · 电压"))
            self.metrics[i][0].setText("—" if value is None else f"{value:.5f}")
            self.metrics[i][1].setText(f"{calibration.unit} · CH {i+1} · {source}")

    def pause_scan(self):
        if not self.engine: return
        boundary='行' if isinstance(self.engine,ContinuousEngine) else '采集点'
        if self.engine.pause_requested.is_set():
            self.engine.request_resume(); self.pause_btn.setText("Ⅱ  行间暂停" if boundary=='行' else "Ⅱ  点间暂停"); self.log("继续扫描")
        else:
            self.engine.request_pause(); self.pause_btn.setText("▶  继续扫描"); self.log(f"暂停已请求：完成当前{boundary}后暂停。")

    def stop_scan(self):
        if self.engine: self.engine.request_stop()
        self.manual_stop.set()
        self.stage.setText("已请求停止调度 · 已下发运动可能仍在执行")
        self.log("停止请求：不再调度后续移动。未发送 M112；该固件的硬件急停行为未验证。")
        self.update_controls()

    def query_position(self):
        if not self.connected or self.faulted or self.task is not None:
            return

        def show_position(xyz):
            self.handle_event("position", xyz)
            coordinates = "  ".join(f"{axis} {value:.2f}" for axis, value in zip("XYZ", xyz))
            message = f"已读取逻辑坐标 · {coordinates} mm"
            self.stage.setText(message)
            self.log(message)

        self.stage.setText("正在读取位置…")
        self.run_task(self.printer.position, show_position, "query_position")

    def jog(self,axis,sign):
        try: c=self.config(); c.validate()
        except Exception as e: self.warning(e); return
        self.manual_stop.clear(); step=self.jog_step.value()
        def move():
            xyz=list(self.printer.position()); xyz["XYZ".index(axis)]+=sign*step
            if not c.simulation and any(value<0 for value in xyz):
                raise ValueError("目标超出当前主板的非负坐标范围；未发送移动。请先定位并登记实验中心坐标。")
            c.check_position(xyz); self.printer.move(xyz,c.feed,self.manual_stop)
            result=self.printer.position()
            if any(abs(a-b)>c.tolerance for a,b in zip(xyz,result)): raise RuntimeError("点动后的逻辑坐标与目标不符")
            return result
        def done(xyz): self.handle_event("position",xyz); self.stage.setText("点动完成")
        self.stage.setText(f"{axis} 轴点动中…"); self.run_task(move,done)

    def home(self):
        axis,ok=W.QInputDialog.getItem(self,"单轴回零","选择轴（回零会运动，请先清理行程）：",["X","Y","Z"],0,False)
        if not ok: return
        if self.mode.currentIndex()==1:
            answer=W.QMessageBox.question(self,"确认单轴回零",f"即将发送 G28 {axis}。\n请确认限位开关有效、探头不会碰撞，Z 轴回零不会压坏试样。\n回零后需重新确认参考坐标。",W.QMessageBox.StandardButton.Yes|W.QMessageBox.StandardButton.No,W.QMessageBox.StandardButton.No)
            if answer!=W.QMessageBox.StandardButton.Yes: return
        self.reference.setChecked(False)
        def run(): self.printer.home(axis); return self.printer.position()
        def done(xyz):
            self.handle_event("position", xyz)
            self.stage.setText(f"{axis} 轴回零指令已结束 · 请核实参考坐标")
        self.stage.setText(f"{axis} 轴回零中 · 调度停止无法中断已下发回零")
        self.run_task(run,done,"home")

    def bounds_dialog(self):
        d=W.QDialog(self); d.setWindowTitle("实测安全范围与逻辑位置容差"); l=W.QVBoxLayout(d)
        note=W.QLabel("以下初始值是示例。按改装后的探头、夹具和限位实测填写。\n软件只校验目标坐标，不负责检测机械碰撞或丢步。"); note.setWordWrap(True); l.addWidget(note)
        form=W.QFormLayout(); fields={}
        for axis in "XYZ":
            row=W.QWidget(); r=W.QHBoxLayout(row); r.setContentsMargins(0,0,0,0)
            a=self.spin(self.bounds[axis][0]); b=self.spin(self.bounds[axis][1]); r.addWidget(a); r.addWidget(W.QLabel("至")); r.addWidget(b)
            fields[axis]=(a,b); form.addRow(axis+" / mm",row)
        tol=self.spin(self.tolerance,.001,2,3); form.addRow("M114 容差 mm",tol); l.addLayout(form)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(d.accept); buttons.rejected.connect(d.reject); l.addWidget(buttons)
        if d.exec()!=W.QDialog.DialogCode.Accepted: return
        bounds={a:[x.value() for x in pair] for a,pair in fields.items()}
        if any(lo>=hi for lo,hi in bounds.values()): self.warning("安全下限必须小于上限"); return
        self.bounds=bounds; self.tolerance=tol.value(); self.reference.setChecked(False); self.save_settings()
        self.log("安全范围已更新；实机需重新确认参考坐标。")

    def calibration_dialog(self):
        d=W.QDialog(self); d.setWindowTitle("三通道标定 · B = (V − V₀) / S"); l=W.QVBoxLayout(d)
        note=W.QLabel("S 单位 V/mT，V₀ 单位 V。请按独立标定结果填写。\n通道对应哪个方向须按接线核对；非共点探头不可直接视为同一点的三轴磁场。"); note.setWordWrap(True); l.addWidget(note)
        enabled=W.QCheckBox("启用已核实的标定参数，换算并显示 mT"); enabled.setChecked(self.calibration.enabled); l.addWidget(enabled)
        grid=W.QGridLayout(); fields=[]
        for col,text in enumerate(["通道","名称 / 方向","V₀ / V","S / (V/mT)"]): grid.addWidget(W.QLabel(text),0,col)
        for i in range(3):
            name=W.QLineEdit(self.calibration.labels[i]); zero=self.spin(self.calibration.offsets[i],-10000,10000,6); sens=self.spin(self.calibration.sensitivities[i],-10000,10000,6)
            grid.addWidget(W.QLabel(str(i+1)),i+1,0)
            for j,w in enumerate((name,zero,sens),1): grid.addWidget(w,i+1,j)
            fields.append((name,zero,sens))
        l.addLayout(grid)
        b=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel); b.accepted.connect(d.accept); b.rejected.connect(d.reject); l.addWidget(b)
        if d.exec()!=W.QDialog.DialogCode.Accepted: return
        c=Calibration(enabled.isChecked(),[x[1].value() for x in fields],[x[2].value() for x in fields],[x[0].text() or f"CH{i+1}" for i,x in enumerate(fields)])
        try: c.validate()
        except Exception as e: self.warning(e); return
        self.calibration=c; self.preview(silent=True); self.log("标定设置已更新；CSV 同时保留原始电压。")

    @QtCore.Slot(str,object)
    def handle_event(self,kind,data):
        if kind=="log": self.log(data)
        elif kind=="telemetry":
            self.trajectory.append(data)
            if len(self.trajectory)>10000: self.trajectory=self.trajectory[-10000:]
            logical=data["logical"]; counted=data["step_position"]
            self.handle_event("position",logical)
            estimates=[p for p in self.trajectory if p["step_position"] is not None]
            vertical=self.trajectory_vertical_index
            self.motion_target.setData([p["logical"][0] for p in self.trajectory],[p["logical"][vertical] for p in self.trajectory])
            if estimates:
                self.motion_path.setData([p["step_position"][0] for p in estimates],[p["step_position"][vertical] for p in estimates])
                first=self.trajectory[0]["monotonic"]
                for i,curve in enumerate(self.position_curves): curve.setData([p["monotonic"]-first for p in estimates],[p["step_position"][i] for p in estimates])
            if counted is not None:
                self.trajectory_status.setText("计步估计 XYZ = "+" / ".join(f"{v:.2f}" for v in counted)+" mm  ·  命令逻辑 XYZ = "+" / ".join(f"{v:.2f}" for v in logical)+" mm\n主板 Count 回报；不检测机械丢步。遥测频率受固件与 USB 通信影响。")
            else: self.trajectory_status.setText("该固件未返回 Count 字段，只能显示逻辑位置；未生成运动插值。")
            if data["source"]!="SIMULATED":
                if self.trajectory_stream is None:
                    folder=PROJECT/"magnetic_data"/"motion_logs"; folder.mkdir(parents=True,exist_ok=True)
                    self.trajectory_path=folder/(datetime.now().strftime("%Y%m%d_%H%M%S_")+uuid.uuid4().hex[:6]+".csv")
                    self.trajectory_stream=self.trajectory_path.open("w",newline="",encoding="utf-8-sig")
                    self.trajectory_writer=csv.writer(self.trajectory_stream)
                    self.trajectory_writer.writerow(["utc","monotonic_s","logical_x_mm","logical_y_mm","logical_z_mm","step_x_mm","step_y_mm","step_z_mm","source"])
                    self.log("移动遥测保存至："+str(self.trajectory_path))
                self.trajectory_writer.writerow([datetime.now().astimezone().isoformat(),data["monotonic"],*logical,*(counted if counted is not None else ("","","")),data["source"]])
                self.trajectory_stream.flush()
        elif kind=="stage": self.stage.setText(data)
        elif kind=="position":
            self.current_xyz=tuple(data)
            self.position_label.setText("  ".join(f"{a} {v:7.2f}" for a,v in zip("XYZ",data)))
            self.live_position.setText("XYZ（逻辑） "+" / ".join(f"{v:.2f}" for v in data)+" mm")
            c=self.active_config or self.config(); self.marker.setData([data[0]],[data[1 if c.plane=="XY" else 2]])
        elif kind=="session":
            self.session_path=Path(data); self.log("自动保存会话："+data); self.statusBar().showMessage(data)
        elif kind=="sample":
            c=self.active_config; values=data["values"]
            if self.t0 is None: self.t0=data["time"]
            self.times.append(data["time"]-self.t0)
            self.show_sample_values(c, values, "模拟" if c.simulation else "SDK 读数")
            for i in range(3):
                self.traces[i].append(values[i])
            if len(self.times)>3000:
                self.times=self.times[-3000:]; self.traces=[v[-3000:] for v in self.traces]
            for curve,values in zip(self.curves,self.traces): curve.setData(self.times,values)
        elif kind=='continuous_progress':
            self.continuous_rows_done=data['done']
            self.progress.setValue(round(data['done']/data['total']*100))
            self.progress_text.setText(f"{data['done']} / {data['total']} 行 · {data['samples']} 组电压")
        elif kind=="point":
            self.records.append(data); row,col=data["row"],data["col"]
            if row>=0 and col>=0 and self.grid is not None:
                self.grid[row,col,:]=[data[f"display{i}"] for i in (1,2,3)]; self.refresh_heatmap()
            r=self.table.rowCount(); self.table.insertRow(r)
            values=[str(data["point_id"])]+[f"{data[k]:.3f}" for k in ("x_mm","y_mm","z_mm")]+[f"{data[f'display{i}']:.6f}" for i in (1,2,3)]+[str(data["sample_count"]),data["display_unit"]]
            for col,value in enumerate(values): self.table.setItem(r,col,W.QTableWidgetItem(value))
            total=len(self.plan) if row>=0 else 1; done=sum(1 for p in self.records if (p["row"]>=0)==(row>=0))
            self.progress.setValue(round(done/total*100)); self.progress_text.setText(f"{done} / {total} 点")
        elif kind=="finished":
            state={"complete":"采集完成","stopped":"调度已停止","error":"采集失败"}[data["status"]]
            if data.get('stop_reason')=='time_limit': state='已到扫描时限 · 调度停止'
            self.stage.setText(state+(" · "+data["error"] if data["error"] else " · 数据已保存"))
            self.log(state+"："+data["path"]+ ("；"+data["error"] if data["error"] else ""))
            if data["status"]=="error" and self.mode.currentIndex()==1:
                self.faulted=True; self.reference.setChecked(False); self.connection_status.setText("● 通信异常 · 请断开后重连")
            self.pause_btn.setText("Ⅱ  点间暂停")

    def open_output(self):
        OUTPUT.parent.mkdir(parents=True,exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.session_path or OUTPUT.parent)))

    def save_png(self):
        folder=self.session_path or OUTPUT; folder.mkdir(parents=True,exist_ok=True)
        path=folder/("map_SIM_" if self.active_config.simulation else "map_REAL_")
        path=Path(str(path)+time.strftime("%H%M%S")+".png")
        import pyqtgraph.exporters
        exporter=pg.exporters.ImageExporter(self.map_plot)
        exporter.parameters()["width"]=1500; exporter.export(str(path)); self.log("图像已保存："+str(path))

    def closeEvent(self,event):
        if self.task is not None:
            self.stop_scan(); self.statusBar().showMessage("正在停止调度；请等待当前任务结束后关闭窗口。")
            event.ignore(); return
        self.monitor_timer.stop()
        if self.connected:
            # SDK shutdown may block, so close it in a worker and ask the OS to close once idle.
            def close_devices():
                try:
                    if self.sensor: self.sensor.close()
                finally: self.printer.close()
            self.run_task(close_devices,lambda _:(setattr(self,"connected",False),QtCore.QTimer.singleShot(100,self.close)),"disconnect")
            event.ignore(); return
        if self.trajectory_stream: self.trajectory_stream.close(); self.trajectory_stream=None
        self.close_monitor_log()
        self.save_settings(); event.accept()


def main():
    app=W.QApplication(sys.argv); app.setStyle("Fusion"); app.setStyleSheet(STYLE)
    font=QtGui.QFont("Microsoft YaHei UI",9); app.setFont(font)
    window=Window(); window.show()
    sys.exit(app.exec())


if __name__=="__main__": main()
