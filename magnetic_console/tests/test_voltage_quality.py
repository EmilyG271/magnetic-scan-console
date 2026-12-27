import unittest
from devices import YixiSensor


class VoltageQualityTests(unittest.TestCase):
    def sensor(self,values):
        sensor=YixiSensor(['','',''],'unused')
        sensor._request=lambda command:dict(values=values,channel_elapsed_ms=[[0,1]]*3,discarded_samples=[0]*3)
        return sensor

    def test_uncalibrated_adc_counts_are_rejected(self):
        for channel in range(3):
            values=[.01,.36,-.05]; values[channel]=31637
            with self.assertRaisesRegex(RuntimeError,'5 V'):
                self.sensor(values).read((50,0,50))

    def test_valid_voltage_and_host_timing_remain_raw(self):
        values,timing=self.sensor([.01,.36,-.05]).read((50,0,50))
        self.assertEqual(values,[.01,.36,-.05])
        self.assertGreaterEqual(timing['response_end'],timing['request_start'])


if __name__=='__main__': unittest.main()
