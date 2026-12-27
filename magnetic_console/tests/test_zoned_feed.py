import unittest
from acquisition import segment_feed

class ZoneTests(unittest.TestCase):
    def test_rows_and_boundary_crossings(self):
        profile=dict(center_z_mm=60,slow_half_width_mm=20,slow_feed_mm_min=180,fast_feed_mm_min=540)
        for z,expected in [(10,540),(38,540),(40,180),(60,180),(80,180),(82,540),(110,540)]:
            self.assertEqual(segment_feed((10,0,z),(110,0,z),profile,60),expected)
        self.assertEqual(segment_feed((10,0,38),(10,0,40),profile,60),180)
        self.assertEqual(segment_feed((60,0,60),(10,0,10),profile,60),180)
        self.assertEqual(segment_feed((10,0,38),(10,0,82),profile,60),180)

if __name__=='__main__': unittest.main()
