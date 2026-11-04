"""A launch parent must let its mapping children shut down DDS exactly once."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from h7_web_gateway.h7_process_manager import ProcessManager


FIXTURE = '''
from pathlib import Path
import signal,subprocess,sys,time
folder=Path(sys.argv[1])
if len(sys.argv)>2:
    def shutdown(*_):
        signal.signal(signal.SIGINT,signal.SIG_DFL)
        (folder/'signal').write_text('received')
        time.sleep(.2)
        sys.exit(0)
    signal.signal(signal.SIGINT,shutdown)
    (folder/'child_ready').touch()
    while True:time.sleep(.01)
else:
    child=subprocess.Popen([sys.executable,__file__,str(folder),'child'])
    signal.signal(signal.SIGINT,lambda *_:child.send_signal(signal.SIGINT))
    while not (folder/'child_ready').exists():time.sleep(.01)
    (folder/'ready').touch()
    code=child.wait()
    (folder/'child_exit').write_text(str(code))
'''


class MappingShutdown(unittest.TestCase):
    def test_launch_parent_does_not_interrupt_child_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            fixture=folder/'launcher.py'
            fixture.write_text(FIXTURE)
            manager=ProcessManager({'mapping':[sys.executable,str(fixture),str(folder)]},folder/'logs')
            try:
                manager.start('mapping')
                end=time.monotonic()+5
                while not (folder/'ready').exists() and time.monotonic()<end:time.sleep(.02)
                self.assertTrue((folder/'ready').exists(),'Launcher did not start')
                manager.stop('mapping')
                self.assertEqual((folder/'child_exit').read_text(),'0')
                self.assertTrue((folder/'signal').exists())
                self.assertFalse(manager.running('mapping'))
            finally:
                manager.close()


if __name__=='__main__':unittest.main(verbosity=2)
