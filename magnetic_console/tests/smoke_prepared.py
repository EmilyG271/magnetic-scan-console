"""Verify adaptive GUI starts the displayed 1243-point path without hardware IO."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import sys
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6 import QtWidgets as W
import app as console
from core import ScanConfig
from prepared import centered_config,centered_points,apply_config
from tools.prepare_adaptive_scan_offline import make_plan


def forbidden(*args,**kwargs): raise AssertionError('Hardware access forbidden')
console.SerialPrinter=forbidden; console.YixiSensor=forbidden
application=W.QApplication([])
with tempfile.TemporaryDirectory() as folder:
    console.SETTINGS=Path(folder)/'settings.json'
    w=console.Window(); w.monitor_timer.stop()
    errors=[]; w.warning=lambda error:errors.append(str(error))
    spec=make_plan()['scan']; center=(50,0,50)
    base=ScanConfig(bounds={'X':[0,120],'Y':[0,100],'Z':[0,120]})
    w.bounds=base.bounds
    config=centered_config(base,center,spec)
    points=centered_points(config,center,spec)
    w.connection['max_duration_s']=1800
    apply_config(w,config,points)
    assert len(w.plan)==1243 and w.grid is None
    assert '1243' in w.plan_info.text() and '30' in w.plan_info.text()
    dispatched=[]; w.start_engine=lambda p,move:dispatched.append((p,move))
    w.start_scan()
    assert len(dispatched)==1 and dispatched[0]==(points,True)
    record=dict(point_id=1,row=0,col=0,x_mm=10,y_mm=0,z_mm=10,
        display1=1,display2=2,display3=3,sample_count=1,display_unit='V')
    w.handle_event('point',record)
    assert w.progress_text.text()=='1 / 1243 点'
    w.feed.setValue(721); w.start_scan()
    assert len(dispatched)==1 and errors and '参数已改变' in errors[-1]
    w.close(); application.processEvents()
print('ADAPTIVE GUI PASS: no hardware, exact preview/start path, progress, changed settings rejected')
