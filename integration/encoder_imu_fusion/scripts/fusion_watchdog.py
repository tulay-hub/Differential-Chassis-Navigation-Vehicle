"""Thread-safe input freshness. A recovered input never clears a latched fault."""
import threading


class InputWatchdog:
    def __init__(self):
        self.lock=threading.RLock()
        self.last={'wheel':None,'imu':None}
        self.ever_live=False
        self.fault_reason=None

    def observe(self,source,now):
        with self.lock:
            previous=self.last[source]
            if self.ever_live and previous is not None and now-previous>2:
                self.fault_reason=self.fault_reason or source+' input gap over 2s'
            self.last[source]=now

    def state(self,now):
        with self.lock:
            ages={key:None if stamp is None else max(0,now-stamp) for key,stamp in self.last.items()}
            if self.ever_live and any(age is None or age>2 for age in ages.values()):
                self.fault_reason=self.fault_reason or 'input gap over 2s'
            healthy=(self.fault_reason is None and ages['wheel'] is not None and ages['imu'] is not None
                     and ages['wheel']<.5 and ages['imu']<.25)
            return {'healthy':healthy,'restart_required':self.fault_reason is not None,
                    'fault_reason':self.fault_reason,'wheel_age_s':ages['wheel'],'imu_age_s':ages['imu']}

    def mark_output(self):
        with self.lock:self.ever_live=True
