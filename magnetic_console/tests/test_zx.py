import csv,json,tempfile,unittest
from pathlib import Path
from core import ScanConfig
from prepared import centered_config,centered_points
from continuous import ContinuousEngine,scan_rows
from test_continuous import MovingPrinter,Sensor

class ZXTests(unittest.TestCase):
    def plan(self):
        return dict(x_offsets_mm=[-30,30],z_offsets_mm=[-15,15],step_mm=2,
                    feed_mm_min=60,continuous_fast_axis='Z',samples_per_point=1,settle_ms=0)
    def test_exact_requested_rectangle_and_z_snake(self):
        cfg=centered_config(ScanConfig(bounds={'X':[-100,120],'Y':[0,100],'Z':[-100,120]}),(41,0,98),self.plan())
        points=centered_points(cfg,(41,0,98),self.plan());rows=scan_rows(points,'Z')
        self.assertEqual((len(points),len(rows)),(496,31))
        self.assertEqual(points[0]['xyz'],(11,0,83));self.assertEqual(points[-1]['xyz'],(71,0,113))
        self.assertEqual({p['xyz'][2] for p in points},set(range(83,114,2)))
        self.assertTrue(all(len(row)==16 and len({p['xyz'][0] for p in row})==1 for row in rows))
        self.assertEqual(rows[1][0]['xyz'],(13,0,113))
        with self.assertRaises(ValueError):scan_rows(points,'X')
    def test_z_rows_execute_and_save_axis(self):
        cfg=ScanConfig(plane='XZ',a_start=50,a_end=52,a_step=2,b_start=20,b_end=22,b_step=2,fixed=0,feed=60)
        plan=dict(continuous_fast_axis='Z')
        points=centered_points(cfg,(50,0,20),plan)
        with tempfile.TemporaryDirectory() as tmp:
            printer=MovingPrinter();engine=ContinuousEngine(printer,Sensor(),cfg,tmp,{'continuous_fast_axis':'Z'})
            self.assertEqual(engine.run(points),'complete')
            self.assertEqual(printer.moves,[(50,0,20),(50,0,22),(52,0,22),(52,0,20)])
            meta=json.loads((engine.session_path/'session.json').read_text(encoding='utf-8'))
            self.assertEqual(meta['continuous_fast_axis'],'Z');self.assertEqual(meta['completed_rows'],2)
    def test_no_x_profile_on_z_rows(self):
        cfg=ScanConfig(plane='XZ',a_start=50,a_end=52,a_step=2,b_start=20,b_end=22,b_step=2,fixed=0)
        points=centered_points(cfg,(50,0,20),{'continuous_fast_axis':'Z'})
        with tempfile.TemporaryDirectory() as tmp:
            p=MovingPrinter()
            with self.assertRaises(ValueError):
                ContinuousEngine(p,Sensor(),cfg,tmp,{'continuous_fast_axis':'Z','x_speed_profile':{}}).run(points)
            self.assertFalse(p.moves)
