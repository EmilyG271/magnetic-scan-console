"""Own-app UI integration test. Uses only simulation, with all hardware constructors trapped."""
import os
import sys
if '--native' not in sys.argv: os.environ['QT_QPA_PLATFORM']='offscreen'
import json
from pathlib import Path
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6 import QtWidgets as W, QtGui
import app as console

def forbidden(*args,**kwargs): raise AssertionError('Hardware access is forbidden in this test')
console.SerialPrinter=forbidden; console.YixiSensor=forbidden
app=W.QApplication([]); app.setStyle('Fusion'); app.setStyleSheet(console.STYLE)
app.setFont(QtGui.QFont('Microsoft YaHei UI',9))
artifact=console.ROOT/'artifacts'; artifact.mkdir(exist_ok=True)

def until(condition,timeout=15):
    end=time.monotonic()+timeout
    while not condition():
        app.processEvents(); time.sleep(.005)
        if time.monotonic()>end: raise TimeoutError('GUI condition timed out')
    app.processEvents()

with tempfile.TemporaryDirectory() as directory:
    console.SETTINGS=Path(directory)/'settings.json'; console.OUTPUT=Path(directory)/'sessions'
    w=console.Window(); w.show(); app.processEvents()
    assert not w.connected and w.mode.currentIndex()==0 and not w.start_btn.isEnabled()
    w.grab().save(str(artifact/'console_idle.png'))
    w.connect_btn.click(); until(lambda:w.connected and w.task is None)
    assert w.start_btn.isEnabled() and not w.home_btn.isHidden()
    w.ranges[0][1].setValue(58); w.ranges[1][1].setValue(54)
    w.preview_btn.click(); assert len(w.plan)==15
    w.start_btn.click(); until(lambda:len(w.records)>=2)
    w.pause_btn.click(); until(lambda:w.stage.text().startswith('已暂停'))
    count=len(w.records); until(lambda:len(w.records)==count)
    w.pause_btn.click(); until(lambda:w.task is None)
    assert len(w.records)==15 and w.progress.value()==100
    assert '采集完成' in w.stage.text()
    meta=json.loads((w.session_path/'session.json').read_text(encoding='utf-8'))
    assert meta['status']=='complete' and meta['point_count']==15
    assert w.table.rowCount()==15 and w.grid.shape==(3,5,3)
    assert len(w.trajectory)>=15
    assert w.grid[:,:,2].min()>0
    w.grab().save(str(artifact/'console_scan.png'))
    w.save_png(); assert list(w.session_path.glob('map_SIM_*.png'))
    w.single_btn.click(); until(lambda:w.task is None)
    assert len(w.records)==1
    w.start_btn.click(); until(lambda:len(w.records)>0)
    w.stop_btn.click(); until(lambda:w.task is None)
    meta=json.loads((w.session_path/'session.json').read_text(encoding='utf-8'))
    assert meta['status']=='stopped' and meta['point_count']<15
    w.connect_btn.click(); until(lambda:not w.connected and w.task is None)
    w.mode.setCurrentIndex(1); assert not w.start_btn.isEnabled()
    assert w.printer_only.isEnabled()
    w.mode.setCurrentIndex(0)
    w.close(); app.processEvents()
print('GUI PASS: offline startup, connect, preview, scan, pause/resume, data, PNG, single, stop, disconnect, hardware guard')
