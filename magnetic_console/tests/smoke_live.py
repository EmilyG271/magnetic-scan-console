"""Exercise live monitoring, calibrated CSV and idle IO scheduling without hardware."""
import csv
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM']='offscreen'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6 import QtWidgets as W
import app as console
from core import Calibration


class Printer:
    simulation=False
    xyz=(4.,5.,6.)
    def __init__(self,*args): self.reads=0; self.moves=0; self.on_position=None
    def connect(self): return 'Mock printer'
    def position(self): self.reads+=1; return self.xyz
    def wait_idle(self): pass
    def move(self,*args): self.moves+=1; raise AssertionError('Unexpected movement')
    def close(self): pass


class Sensor:
    simulation=False
    def __init__(self,*args): self.reads=0
    def connect(self): return 'Mock three-channel SDK'
    def read(self,xyz):
        self.reads+=1
        start=time.monotonic(); time.sleep(.025)
        return [1.125,.75,2.5],{'request_start':start,'response_end':time.monotonic()}
    def close(self): pass


application=W.QApplication([])
console.SerialPrinter=Printer; console.YixiSensor=Sensor

def until(condition):
    deadline=time.monotonic()+10
    while not condition():
        application.processEvents(); time.sleep(.003)
        if time.monotonic()>deadline: raise TimeoutError('GUI task did not finish')
    application.processEvents()


with tempfile.TemporaryDirectory() as directory:
    console.SETTINGS=Path(directory)/'settings.json'
    console.OUTPUT=Path(directory)/'integrated_scans'
    window=console.Window(); window.monitor_timer.stop()
    errors=[]; window.warning=lambda error: errors.append(str(error))
    window.mode.setCurrentIndex(1); window.port.setCurrentText('COM4')
    window.printer_only.setChecked(False)
    window.calibration=Calibration(True,[1.,1.,1.],[.5,-.5,.5],['Bx','By','Bz'])
    window.connect_devices(); until(lambda:window.connected and window.task is None)
    assert not window.reference.isChecked() and window.single_btn.isEnabled()
    assert all(button.isEnabled() for button in window.jog_buttons)
    assert not window.start_btn.isEnabled()
    window.refresh_readings(); active=window.task
    window.refresh_readings(); assert window.task is active
    until(lambda:window.task is None)
    assert window.sensor.reads==2 and window.printer.moves==0
    assert [metric.text() for metric,caption in window.metrics]==['0.25000','0.50000','3.00000']
    assert window.current_xyz==(4.,5.,6.)
    rows=list(csv.DictReader(window.monitor_path.open(encoding='utf-8-sig')))
    assert len(rows)==1 and rows[0]['unit']=='mT'
    assert float(rows[0]['ch1_V'])==1.125 and float(rows[0]['display1'])==.25
    assert float(rows[0]['logical_z_mm'])==6.
    assert json.loads(rows[0]['calibration_json'])['enabled']
    window.monitor_check.setChecked(False); window.refresh_readings()
    assert window.task is None and window.sensor.reads==2
    window.query_position(); until(lambda:window.task is None)
    assert window.printer.moves==0
    window.single_point(); until(lambda:window.task is None)
    assert len(window.records)==1 and window.printer.moves==0
    assert window.records[0]['display_unit']=='mT'
    assert not errors, errors
    window.connect_devices(); until(lambda:not window.connected and window.task is None)
    assert window.monitor_stream is None
    window.close(); application.processEvents()
print('LIVE GUI PASS: no movement, exclusive IO, three channels, calibrated values, position CSV, pause, single-point and disconnect')
