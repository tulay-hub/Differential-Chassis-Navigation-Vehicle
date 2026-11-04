from pathlib import Path
import unittest
from unittest.mock import Mock,patch

from car_base.hardware import Hardware
from car_base.model import Geometry,load_config


class HardwareEnableTransitionTests(unittest.TestCase):
    def setUp(self):
        cfg=load_config(Path(__file__).resolve().parents[1]/'config/base_controller.json')
        self.hw=Hardware(cfg,Geometry.from_config(cfg));self.hw.bus=Mock()
        self.hw.bus.read.side_effect=lambda name:{'watchdog':[500],'targets':[0,0]}[name]
        self.feedback={'status_hex':'0x4141','speed_left_rpm':3.0,'speed_right_rpm':-2.0,
                       'fault_left_hex':'0x0000','fault_right_hex':'0x0000'}

    def test_moving_bits_and_residual_speed_do_not_reject_enable(self):
        with patch.object(self.hw,'read',return_value=self.feedback),patch.object(self.hw,'disable') as disable:
            self.hw.enable()
        disable.assert_not_called()
        self.hw.bus.speeds.assert_called_once_with(0,0)
        self.hw.bus.write_register.assert_any_call(0x2000,500)
        self.hw.bus.write_register.assert_any_call(0x200E,8)

    def test_actual_driver_fault_still_disables_and_reports_code(self):
        for side in ('left','right'):
            with self.subTest(side=side):
                feedback={**self.feedback,f'fault_{side}_hex':'0x0001'}
                with patch.object(self.hw,'read',return_value=feedback),patch.object(self.hw,'disable') as disable:
                    with self.assertRaisesRegex(RuntimeError,'0x0001'):self.hw.enable()
                    disable.assert_called_once()

    def test_not_enabled_or_alarm_state_still_disables(self):
        for status in ('0x0000','0x0040','0xC0C0'):
            with self.subTest(status=status):
                with patch.object(self.hw,'read',return_value={**self.feedback,'status_hex':status}),patch.object(self.hw,'disable') as disable:
                    with self.assertRaisesRegex(RuntimeError,'使能状态异常'):self.hw.enable()
                    disable.assert_called_once()

    def test_failed_readback_or_communication_still_disables(self):
        for name in ('watchdog','targets','communication'):
            with self.subTest(name=name):
                self.hw.bus.read.side_effect=lambda key:([123] if key=='watchdog' else [1,0]) if key==name else {'watchdog':[500],'targets':[0,0]}[key]
                read=patch.object(self.hw,'read',side_effect=OSError('通信超时')) if name=='communication' else patch.object(self.hw,'read',return_value=self.feedback)
                with read,patch.object(self.hw,'disable') as disable:
                    with self.assertRaises((RuntimeError,OSError)):self.hw.enable()
                    disable.assert_called_once()


if __name__=='__main__':unittest.main()
