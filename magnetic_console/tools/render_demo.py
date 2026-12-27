"""Generate a reproducible simulated session and native-window preview, without hardware."""
from pathlib import Path
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6 import QtWidgets as W, QtGui
import app as console

def forbidden(*args,**kwargs): raise AssertionError('No hardware in demo')
console.SerialPrinter=forbidden; console.YixiSensor=forbidden
application=W.QApplication([]); application.setStyle('Fusion'); application.setStyleSheet(console.STYLE)
application.setFont(QtGui.QFont('Microsoft YaHei UI',9))
def until(condition,timeout=90):
    end=time.monotonic()+timeout
    while not condition():
        application.processEvents(); time.sleep(.005)
        if time.monotonic()>end: raise TimeoutError('Demo timed out')
    application.processEvents()
with tempfile.TemporaryDirectory() as directory:
    console.SETTINGS=Path(directory)/'settings.json'
    w=console.Window(); w.show(); application.processEvents()
    w.connect_devices(); until(lambda:w.connected and w.task is None)
    w.start_scan(); until(lambda:w.task is None)
    assert len(w.records)==231
    w.path_toggle.setChecked(False)
    for _ in range(20): application.processEvents(); time.sleep(.015)
    w.grab().save(str(console.ROOT/'artifacts'/'界面预览_模拟扫描.png'))
    w.save_png()
    print('SESSION',w.session_path)
    for s in w.ranges[0]: print('RANGE',s.value(),s.text(),s.lineEdit().geometry(),s.geometry(),s.lineEdit().isVisible())
    print('GRAPHICS',w.graphics.geometry(),w.map_plot.geometry())
    print('TRACE',w.trace_plot.geometry(),w.trace_plot.plotItem.geometry())
    print('WINDOW',w.geometry())
    w.connect_devices(); until(lambda:not w.connected and w.task is None)
    w.close(); application.processEvents()
