import unittest
from core import ScanConfig
from prepared import centered_config,centered_points


class PreparedTests(unittest.TestCase):
    def setUp(self):
        self.plan=dict(x_offsets_mm=[-25,25],z_offsets_mm=[-20,20],step_mm=2,feed_mm_min=60)

    def test_centered_path_and_fixed_y(self):
        config=centered_config(ScanConfig(),(40,7,22),self.plan)
        points=config.points()
        self.assertEqual(len(points),546)
        self.assertEqual(points[0]['xyz'],(15.,7.,2.))
        self.assertEqual({point['xyz'][1] for point in points},{7.})
        self.assertEqual((config.a_end,config.b_end),(65.,42.))
        self.assertFalse(config.calibration.enabled)

    def test_reset_coordinates_do_not_start_a_negative_path(self):
        with self.assertRaises(ValueError):
            centered_config(ScanConfig(),(0,0,0),self.plan)

    def test_mixed_spacing_boundaries_and_snake(self):
        plan=dict(x_offsets_mm=[-40,40],z_offsets_mm=[-40,40],step_mm=2.5,
            feed_mm_min=720,step_zones=[
                dict(z_offsets_mm=[-40,-10],step_mm=2.5),
                dict(z_offsets_mm=[-10,10],step_mm=2),
                dict(z_offsets_mm=[10,40],step_mm=2.5)])
        base=ScanConfig(bounds={'X':[0,120],'Y':[0,100],'Z':[0,120]})
        c=centered_config(base,(50,7,50),plan)
        points=centered_points(c,(50,7,50),plan)
        self.assertEqual(len(points),1243)
        self.assertEqual(len({p['xyz'] for p in points}),1243)
        rows={}
        for p in points: rows.setdefault(p['row'],[]).append(p['xyz'])
        self.assertEqual(len(rows),35)
        for index, row in rows.items():
            step=2 if abs(row[0][2]-50)<=10 else 2.5
            self.assertEqual(len(row),41 if step==2 else 33)
            self.assertTrue(all(abs(b[0]-a[0])==step for a,b in zip(row,row[1:])))
            self.assertEqual(row[0][0],10 if index%2==0 else 90)
            self.assertEqual({p[1] for p in row},{7})
        self.assertEqual(points[0]['xyz'],(10,7,10))
        self.assertEqual(points[-1]['xyz'],(90,7,90))
        plan['step_zones'][1]['z_offsets_mm'][0]=-8
        with self.assertRaises(ValueError): centered_points(c,(50,7,50),plan)


if __name__=='__main__': unittest.main()
