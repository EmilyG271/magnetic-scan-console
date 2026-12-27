import unittest
from core import ScanConfig
from reference import register_local_reference


class Printer:
    def __init__(self): self.xyz=(0,0,0); self.commands=[]
    def command(self,text,timeout=5):
        self.commands.append(text)
        if text.startswith('G92 '):
            values=list(self.xyz)
            for field in text.split()[1:]: values['XYZ'.index(field[0])]=float(field[1:])
            self.xyz=tuple(values)
    def position(self): self.commands.append('M114'); return self.xyz


class ReferenceTests(unittest.TestCase):
    def test_registers_only_requested_axes_without_motion(self):
        printer=Printer()
        result=register_local_reference(printer,ScanConfig(),{'X':50,'Z':50},[0,0,0])
        self.assertEqual(result['after_logical_mm'],(50,0,50))
        self.assertEqual(printer.commands,['M400','M114','G92 X50.0000 Z50.0000','M114'])
        self.assertFalse(result['motion_command_sent'])

    def test_changed_position_is_not_overwritten(self):
        printer=Printer(); printer.xyz=(1,0,0)
        with self.assertRaises(ValueError):
            register_local_reference(printer,ScanConfig(),{'X':50,'Z':50},[0,0,0])
        self.assertEqual(printer.commands,['M400','M114'])

    def test_invalid_reference_never_sends_a_command(self):
        for axes in ({'E':50},{'X':float('nan')},{'X':-1},{'X':101}):
            printer=Printer()
            with self.assertRaises(ValueError):
                register_local_reference(printer,ScanConfig(),axes,[0,0,0])
            self.assertEqual(printer.commands,[])


if __name__=='__main__': unittest.main()
