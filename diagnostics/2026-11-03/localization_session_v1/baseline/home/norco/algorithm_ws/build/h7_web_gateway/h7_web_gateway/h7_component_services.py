"""Fixed systemd input components; algorithms retain their own process groups."""
import subprocess
import threading
import time
from .h7_process_manager import ProcessManager

UNITS = {'driver': 'h7-platform-lidar.service', 'fusion': 'h7-platform-fusion.service',
         'scan': 'h7-platform-scan.service'}

class ComponentServices:
    def __init__(self):
        self.lock = threading.RLock()
        self.updated = -1.
        self.states = {}

    def state(self, name):
        unit = UNITS[name]
        with self.lock:
            if time.monotonic()-self.updated >= 1:
                result = subprocess.run(['systemctl', 'show', *UNITS.values(),
                                         '--property=Id,ActiveState,MainPID'],
                                        capture_output=True, text=True, timeout=3, check=True)
                states = {}
                for block in result.stdout.strip().split('\n\n'):
                    fields = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
                    if fields.get('Id'):
                        states[fields['Id']] = fields
                self.states = states
                self.updated = time.monotonic()
            return self.states.get(unit, {})

    def running(self, name):
        state = self.state(name)
        return state.get('ActiveState') == 'active' and int(state.get('MainPID', 0)) > 0

    def identity(self, name):
        state = self.state(name)
        return int(state.get('MainPID', 0)) or None

    def change(self, name, operation):
        if name not in UNITS or operation not in ('start', 'stop'):
            raise ValueError('Unknown managed input operation')
        if operation == 'start':
            subprocess.run(['sudo', '-n', 'systemctl', 'reset-failed', UNITS[name]],
                           check=True, capture_output=True, text=True, timeout=5)
        subprocess.run(['sudo', '-n', 'systemctl', operation, UNITS[name]],
                       check=True, capture_output=True, text=True, timeout=50)
        with self.lock:
            self.updated = -1.

class ManagedProcesses(ProcessManager):
    def __init__(self, commands, log_directory, services=None):
        super().__init__(commands, log_directory)
        self.services = services or ComponentServices()

    def running(self, name):
        return self.services.running(name) if name in UNITS else super().running(name)

    def identity(self, name):
        return self.services.identity(name) if name in UNITS else super().identity(name)

    def start(self, name, extra=()):
        if name not in UNITS:
            return super().start(name, extra)
        if extra:
            raise ValueError('Input units do not accept arbitrary arguments')
        self.services.change(name, 'start')
        return self.identity(name)

    def stop(self, name, timeout=5):
        if name not in UNITS:
            return super().stop(name, timeout)
        was_running = self.running(name)
        self.services.change(name, 'stop')
        return was_running

    # close() only stops algorithms started by this gateway. Independently
    # managed input units stay alive across a gateway restart.

