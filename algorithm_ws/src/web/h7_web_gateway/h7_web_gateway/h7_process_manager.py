"""Manage only process groups started by this gateway instance."""
import os
from pathlib import Path
import signal
import subprocess
import threading
import time


class ProcessManager:
    def __init__(self,commands,log_directory):
        self.commands=dict(commands);self.log_directory=Path(log_directory);self.lock=threading.RLock();self.processes={}

    def running(self,name):
        with self.lock:
            process=self.processes.get(name)
            return bool(process and process.poll() is None)

    def identity(self,name):
        with self.lock:
            process=self.processes.get(name)
            return process.pid if process and process.poll() is None else None

    def start(self,name,extra=()):
        with self.lock:
            if name not in self.commands:raise ValueError('不允许的进程类型')
            if self.running(name):raise ValueError('该进程已由网关启动')
            if not isinstance(extra,(tuple,list)) or any(not isinstance(x,str) or '\x00' in x for x in extra):
                raise ValueError('进程参数无效')
            command=[*self.commands[name],*extra]
            self.log_directory.mkdir(parents=True,exist_ok=True,mode=0o750)
            with (self.log_directory/(name+'.log')).open('ab',buffering=0) as output:
                process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
            self.processes[name]=process
            return process.pid

    def wait(self,name,timeout):
        with self.lock:process=self.processes.get(name)
        if not process:raise ValueError('进程不属于当前网关')
        try:return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:raise TimeoutError('进程等待超时') from None

    def stop(self,name,timeout=5):
        with self.lock:
            process=self.processes.get(name)
            if not process:return False
            if process.poll() is not None:self.processes.pop(name,None);return False
            try:
                if os.getpgid(process.pid)!=process.pid:raise RuntimeError('进程组身份变化，拒绝停止')
                if name == 'mapping':
                    # ros2 launch forwards SIGINT to its children. Sending it
                    # to the whole group as well interrupts DDS teardown twice.
                    process.send_signal(signal.SIGINT)
                else:
                    os.killpg(process.pid,signal.SIGINT)
                try:process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    if os.getpgid(process.pid)!=process.pid:raise RuntimeError('进程组身份变化，拒绝停止')
                    os.killpg(process.pid,signal.SIGTERM);process.wait(timeout=timeout)
            except ProcessLookupError:pass
            self.processes.pop(name,None);return True

    def close(self):
        for name in list(self.processes):
            try:self.stop(name)
            except (OSError,RuntimeError,subprocess.TimeoutExpired):pass
