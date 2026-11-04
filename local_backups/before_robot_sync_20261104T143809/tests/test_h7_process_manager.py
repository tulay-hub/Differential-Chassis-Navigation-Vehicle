from pathlib import Path
import sys
import tempfile
import time
import unittest

from car_base.h7_process_manager import ProcessManager


class ProcessManagerTests(unittest.TestCase):
    def test_only_owned_groups_are_started_and_stopped(self):
        with tempfile.TemporaryDirectory(prefix='h7_process_') as folder:
            manager=ProcessManager({'test':[sys.executable,'-c','import time; time.sleep(30)']},Path(folder)/'logs')
            try:
                pid=manager.start('test');self.assertGreater(pid,0);self.assertTrue(manager.running('test'))
                with self.assertRaises(ValueError):manager.start('test')
                with self.assertRaises(ValueError):manager.start('other')
                self.assertFalse(manager.stop('other'))
                self.assertTrue(manager.stop('test'));self.assertFalse(manager.running('test'))
            finally:manager.close()

    def test_invalid_arguments_cannot_become_a_command(self):
        with tempfile.TemporaryDirectory(prefix='h7_process_') as folder:
            manager=ProcessManager({'test':[sys.executable]},Path(folder)/'logs')
            with self.assertRaises(ValueError):manager.start('test',['bad\x00argument'])


if __name__=='__main__':unittest.main()
