import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import ScanConfig, Calibration, axis_values
from devices import SerialPrinter, SimPrinter, SimSensor, parse_position, parse_snapshot
from acquisition import ScanEngine


class PlanningTests(unittest.TestCase):
    def test_serpentine_decimal_and_xz(self):
        self.assertEqual(axis_values(.1,.4,.1),[.1,.2,.3,.4])
        c=ScanConfig(a_start=50,a_end=54,a_step=2,b_end=52)
        p=c.points()
        self.assertEqual([v['col'] for v in p],[0,1,2,2,1,0])
        c.plane='XZ'; c.b_start=20; c.b_end=22; c.fixed=50
        self.assertEqual(c.points()[-1]['xyz'],(50.,50,22.))

    def test_invalid_path_before_motion(self):
        for values in ((0,1,.3),(1,0,1),(0,1,0),(0,float('nan'),1)):
            with self.assertRaises(ValueError): axis_values(*values)
        c=ScanConfig(a_end=102)
        with self.assertRaises(ValueError): c.points()

    def test_calibration_and_raw_units(self):
        c=Calibration()
        self.assertEqual(c.convert([1,2,3]),[1,2,3]); self.assertEqual(c.unit,'V')
        c=Calibration(True,[1,1,1],[.5,-.5,1])
        self.assertEqual(c.convert([2,2,3]),[2,-2,2])
        c.sensitivities[0]=0
        with self.assertRaises(ValueError): c.validate()
        with self.assertRaises(ValueError): Calibration().convert([1,float('nan'),3])


class FakeSerial:
    def __init__(self, scripts): self.scripts=scripts; self.pending=[]; self.commands=[]
    def write(self,data):
        command=data.decode().strip(); self.commands.append(command)
        self.pending.extend(self.scripts.get(command,['ok']))
    def flush(self): pass
    def readline(self):
        if self.pending: return (self.pending.pop(0)+'\n').encode()
        time.sleep(.001); return b''
    def close(self): pass


class ProtocolTests(unittest.TestCase):
    def test_telemetry_keeps_target_separate_from_count(self):
        snapshot=parse_snapshot(['X:10Y:0Z:0E:0 Count X:2.25Y:0Z:0'])
        self.assertEqual(snapshot['logical'],(10,0,0))
        self.assertEqual(snapshot['step_position'],(2.25,0,0))
        self.assertIsNone(parse_snapshot(['X:1 Y:2 Z:3'])['step_position'])

    def test_in_motion_queries_precede_m400(self):
        class Moving(FakeSerial):
            def __init__(self): super().__init__({}); self.reads=0
            def write(self,data):
                command=data.decode().strip()
                if command=='M114':
                    self.reads+=1
                    current=0 if self.reads==1 else .5 if self.reads==2 else 1
                    target=0 if self.reads==1 else 1
                    self.scripts['M114']=[f'X:{target}Y:0Z:0 Count X:{current}Y:0Z:0','ok']
                super().write(data)
        snapshots=[]
        p=SerialPrinter('COM3',250000,on_position=snapshots.append); p.serial=Moving()
        p.move((1,0,0),300,threading.Event())
        self.assertTrue(any(s['logical'][0]==1 and s['step_position'][0]==.5 for s in snapshots))
        self.assertGreater(p.serial.commands.index('M400'),p.serial.commands.index('G1 X1.0000 Y0.0000 Z0.0000 F300.0')+1)
    def test_position_uses_logical_not_count(self):
        self.assertEqual(parse_position(['X:-1.50Y:2.0Z:3.25E:0 Count X:999 Y:888 Z:777']),(-1.5,2.,3.25))
        with self.assertRaises(RuntimeError): parse_position(['ok'])

    def test_m400_after_queue_ack(self):
        p=SerialPrinter('COM3',250000)
        p.serial=FakeSerial({'M114':['X:0 Y:0 Z:0','ok']})
        p.move((1,2,3),300,threading.Event())
        self.assertEqual(p.serial.commands,['M114','G90','G1 X1.0000 Y2.0000 Z3.0000 F300.0','M400'])

    def test_firmware_rejections_and_timeout(self):
        for line in ('Error:bad','echo:Unknown command: G1','Resend: 1','!! STOPPED','Printer stopped due to errors. Fix the error and use M999 to restart.'):
            p=SerialPrinter('COM3',250000); p.serial=FakeSerial({'G90':[line]})
            with self.assertRaises(RuntimeError): p.command('G90',.05)
        p=SerialPrinter('COM3',250000); p.serial=FakeSerial({'G90':[]})
        with self.assertRaises(TimeoutError): p.command('G90',.01)

    def test_bridge_hello_offline(self):
        exe=Path(__file__).resolve().parents[1]/'bridge'/'YixiStreamBridge_v2.exe'
        result=subprocess.run([str(exe)],input='{"op":"hello"}\n{"op":"close"}\n',text=True,encoding='utf-8',capture_output=True,timeout=5)
        self.assertEqual(result.returncode,0)
        hello=json.loads(result.stdout.splitlines()[0].lstrip('\ufeff'))
        self.assertEqual(hello['bits'],32); self.assertFalse(hello['native_loaded'])


class AcquisitionTests(unittest.TestCase):
    def config(self): return ScanConfig(a_end=52,b_end=50,samples=3)

    def test_complete_csv_and_timing(self):
        with tempfile.TemporaryDirectory() as directory:
            c=self.config(); p=SimPrinter(); p.connect(); s=SimSensor()
            engine=ScanEngine(p,s,c,directory,{})
            self.assertEqual(engine.run(),'complete')
            path=engine.session.path
            meta=json.loads((path/'session.json').read_text(encoding='utf-8'))
            self.assertEqual((meta['point_count'],meta['sample_count']),(2,6))
            with (path/'points.csv').open(encoding='utf-8-sig') as f: points=list(csv.DictReader(f))
            with (path/'samples.csv').open(encoding='utf-8-sig') as f: samples=list(csv.DictReader(f))
            self.assertEqual(points[0]['display_unit'],'V')
            for sample in samples:
                point=points[int(sample['point_id'])-1]
                self.assertGreaterEqual(float(sample['request_start_monotonic_s']),float(point['stable_monotonic_s']))

    def test_time_limit_keeps_current_point_without_dispatching_next(self):
        class Slow(SimPrinter):
            def __init__(self): super().__init__(); self.moves=0
            def move(self,*args):
                self.moves+=1; time.sleep(.04); super().move(*args)
        with tempfile.TemporaryDirectory() as directory:
            p=Slow(); c=self.config(); c.samples=1
            e=ScanEngine(p,SimSensor(),c,directory,{'max_duration_s':.02})
            self.assertEqual(e.run(),'stopped')
            self.assertEqual(p.moves,1)
            self.assertEqual(e.session.meta['point_count'],1)
            self.assertEqual(e.session.meta['stop_reason'],'time_limit')
            with (e.session.path/'points.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(len(list(csv.DictReader(f))),1)

    def test_pause_then_stop_schedules_no_next_move(self):
        with tempfile.TemporaryDirectory() as directory:
            reached=threading.Event(); paused=threading.Event(); holder={}
            def emit(kind,data):
                if kind=='point': holder['engine'].request_pause(); reached.set()
                if kind=='stage' and data.startswith('已暂停'): paused.set()
            p=SimPrinter(); engine=ScanEngine(p,SimSensor(),self.config(),directory,{},emit); holder['engine']=engine
            t=threading.Thread(target=engine.run); t.start()
            self.assertTrue(reached.wait(2)); self.assertTrue(paused.wait(2))
            first=p.position(); time.sleep(.04); self.assertEqual(p.position(),first)
            engine.request_stop(); t.join(2); self.assertFalse(t.is_alive())
            self.assertEqual(engine.session.meta['status'],'stopped'); self.assertEqual(engine.session.meta['point_count'],1)

    def test_read_failure_keeps_partial_raw_but_no_point_mean(self):
        class Failing(SimSensor):
            def __init__(self): super().__init__(); self.count=0
            def read(self,xyz):
                self.count+=1
                if self.count==2: raise RuntimeError('injected sensor failure')
                return super().read(xyz)
        with tempfile.TemporaryDirectory() as directory:
            engine=ScanEngine(SimPrinter(),Failing(),self.config(),directory,{})
            self.assertEqual(engine.run(),'error')
            self.assertEqual(engine.session.meta['sample_count'],1); self.assertEqual(engine.session.meta['point_count'],0)
            self.assertIn('injected',engine.session.meta['error'])

    def test_position_mismatch_prevents_sampling(self):
        class Slipped(SimPrinter):
            def move(self,xyz,feed,stop): self.xyz=(xyz[0]+1,xyz[1],xyz[2])
        with tempfile.TemporaryDirectory() as directory:
            e=ScanEngine(Slipped(),SimSensor(),self.config(),directory,{})
            self.assertEqual(e.run(),'error'); self.assertEqual(e.session.meta['sample_count'],0)

    def test_out_of_bounds_never_moves(self):
        class NeverMove(SimPrinter):
            def move(self,*args): raise AssertionError('must not move')
        c=self.config(); c.a_end=104
        with tempfile.TemporaryDirectory() as directory:
            e=ScanEngine(NeverMove(),SimSensor(),c,directory,{})
            with self.assertRaises(ValueError): e.run()
            self.assertEqual(list(Path(directory).iterdir()),[])

    def test_mixed_hardware_and_simulation_rejected(self):
        c=self.config(); c.simulation=False
        with tempfile.TemporaryDirectory() as directory:
            e=ScanEngine(SimPrinter(),SimSensor(),c,directory,{})
            with self.assertRaises(ValueError): e.run()
            self.assertEqual(list(Path(directory).iterdir()),[])

    def test_stationary_capture_waits_idle_without_moving(self):
        order=[]
        class Stationary(SimPrinter):
            def move(self,*args): raise AssertionError('stationary capture must not move')
            def wait_idle(self): order.append('idle')
        class Observed(SimSensor):
            def read(self,xyz): order.append('read'); return super().read(xyz)
        c=self.config(); c.samples=1
        with tempfile.TemporaryDirectory() as directory:
            e=ScanEngine(Stationary(),Observed(),c,directory,{})
            self.assertEqual(e.run([dict(id=1,row=-1,col=-1,xyz=(50,50,20))],move=False),'complete')
            self.assertEqual(order,['idle','read'])
            with (e.session.path/'points.csv').open(encoding='utf-8-sig') as f: point=next(csv.DictReader(f))
            self.assertEqual(point['v1_std_V'],'')


if __name__=='__main__': unittest.main(verbosity=2)
