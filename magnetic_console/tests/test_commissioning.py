import sys,threading,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from commissioning import probe_axis

class Printer:
    def __init__(self,trigger=False):self.xyz=[4.,0.,0.];self.moves=[];self.trigger=trigger
    def wait_idle(self):pass
    def command(self,c):return ['y_min: open','y_max: '+('TRIGGERED' if self.trigger else 'open'),'z_min: open','z_max: TRIGGERED']
    def snapshot(self):return dict(logical=list(self.xyz),step_position=list(self.xyz))
    def move(self,xyz,feed,stop):self.xyz=list(xyz);self.moves.append(xyz)
class Tests(unittest.TestCase):
    def test_y_only_in_two_bounded_segments(self):
        p=Printer();result=probe_axis(p,'Y',2,threading.Event(),True)
        self.assertEqual(p.moves,[[4,1,0],[4,2,0]])
        self.assertFalse(result['physical_motion_verified'])
    def test_triggered_limit_blocks_without_motion(self):
        for axis,p in [('Y',Printer(True)),('Z',Printer())]:
            with self.assertRaises(RuntimeError):probe_axis(p,axis,.5,threading.Event(),True)
            self.assertEqual(p.moves,[])
    def test_missing_clearance_blocks_without_motion(self):
        p=Printer()
        with self.assertRaises(ValueError):probe_axis(p,'Y',2,threading.Event())
        self.assertEqual(p.moves,[])
