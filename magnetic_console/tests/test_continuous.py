import csv
import json
import tempfile
import time
import unittest
from pathlib import Path
from core import ScanConfig,Cancelled
from devices import SimSensor
from continuous import ContinuousEngine,z_row_feed


class MovingPrinter:
    simulation=True
    def __init__(self): self.xyz=(50.,0.,20.); self.on_position=None; self.moves=[]
    def position(self): return self.xyz
    def move(self,xyz,feed,stop):
        self.moves.append(tuple(xyz)); before=self.xyz
        for i in range(1,11):
            if stop.wait(.006): raise Cancelled()
            self.xyz=tuple(a+(b-a)*i/10 for a,b in zip(before,xyz))
            if self.on_position: self.on_position(dict(logical=xyz,step_position=self.xyz,
                monotonic=time.monotonic(),source='SIMULATED'))


class Sensor(SimSensor):
    def read(self,xyz):
        start=time.monotonic(); time.sleep(.009)
        values,timing=super().read(xyz); timing['request_start']=start
        return values,timing


class ContinuousTests(unittest.TestCase):
    def config(self):
        return ScanConfig(plane='XZ',a_start=50,a_end=60,a_step=2,
            b_start=20,b_end=22,b_step=2,fixed=0,feed=360)

    def test_whole_rows_with_readings_during_motion(self):
        with tempfile.TemporaryDirectory() as folder:
            p=MovingPrinter(); e=ContinuousEngine(p,Sensor(),self.config(),folder,{})
            self.assertEqual(e.run(),'complete')
            self.assertEqual(p.moves,[(50,0,20),(60,0,20),(60,0,22),(50,0,22)])
            with (e.session_path/'stream_samples.csv').open(encoding='utf-8-sig') as f: samples=list(csv.DictReader(f))
            self.assertGreater(len(samples),4)
            self.assertTrue(any(s['motion_active_at_response']=='True' for s in samples))
            positions=[json.loads(s['position_after_json']) for s in samples]
            self.assertTrue(any(50<p['step_position'][0]<60 for p in positions if p))
            self.assertNotIn('x_mm',samples[0])
            self.assertIsNone(p.on_position)
            meta=json.loads((e.session_path/'session.json').read_text(encoding='utf-8'))
            self.assertEqual(meta['completed_rows'],2)
            self.assertFalse(meta['equal_space_sampling_verified'])

    def test_z_band_selects_x_traverse_speeds(self):
        profile=dict(center_z_mm=71,slow_half_width_mm=10,slow_feed_mm_min=60)
        for z,expected in ((51,120),(59,120),(61,60),(71,60),(81,60),(83,120),(91,120)):
            self.assertEqual(z_row_feed([dict(xyz=(0,0,z))],profile,120),expected)
        with self.assertRaises(ValueError): z_row_feed([dict(xyz=(0,0,71))],profile,120,'Z')
        class Recording(MovingPrinter):
            def __init__(self): super().__init__(); self.feeds=[]
            def move(self,xyz,feed,stop):
                self.feeds.append(feed); super().move(xyz,feed,stop)
        with tempfile.TemporaryDirectory() as folder:
            p=Recording(); c=self.config(); c.b_start=51; c.b_end=91; c.b_step=10; c.feed=120
            c.bounds['Z']=[0,120]
            e=ContinuousEngine(p,Sensor(),c,folder,dict(z_speed_profile=profile))
            self.assertEqual(e.run(),'complete')
            self.assertEqual(p.feeds,[60,120,60,60,60,60,60,60,60,120])

    def test_failure_does_not_dispatch_next_row(self):
        class Broken(Sensor):
            def read(self,xyz): raise RuntimeError('sensor disconnected')
        with tempfile.TemporaryDirectory() as folder:
            p=MovingPrinter(); e=ContinuousEngine(p,Broken(),self.config(),folder,{})
            self.assertEqual(e.run(),'error')
            self.assertEqual(len(p.moves),2)
            self.assertIsNone(p.on_position)
            meta=json.loads((e.session_path/'session.json').read_text(encoding='utf-8'))
            self.assertIn('disconnected',meta['error'])

    def test_invalid_full_path_never_moves(self):
        with tempfile.TemporaryDirectory() as folder:
            p=MovingPrinter(); c=self.config(); c.a_end=102
            with self.assertRaises(ValueError): ContinuousEngine(p,Sensor(),c,folder,{}).run()
            self.assertEqual(p.moves,[])
            self.assertEqual(list(Path(folder).iterdir()),[])

    def test_stop_preserves_samples_and_schedules_no_new_row(self):
        with tempfile.TemporaryDirectory() as folder:
            p=MovingPrinter(); holder={}
            def emit(kind,data):
                if kind=='sample': holder['e'].request_stop()
            e=ContinuousEngine(p,Sensor(),self.config(),folder,{},emit); holder['e']=e
            self.assertEqual(e.run(),'stopped')
            self.assertEqual(len(p.moves),2)
            with (e.session_path/'stream_samples.csv').open(encoding='utf-8-sig') as f:
                self.assertGreaterEqual(len(list(csv.DictReader(f))),1)


if __name__=='__main__': unittest.main()
