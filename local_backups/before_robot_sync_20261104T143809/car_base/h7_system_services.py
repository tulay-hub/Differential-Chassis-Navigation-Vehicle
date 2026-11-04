"""Non-interactive, strictly allow-listed input service control."""
import subprocess

ALLOWED=frozenset(('car-base-ros2.service','car-robot-description.service',
                   'car-lidar-frames.service','car-raw-encoder-odom.service'))
FUSION='car-encoder-imu-fusion.service'


class InputServices:
    def active(self,name):
        if name not in ALLOWED and name!=FUSION:raise ValueError('不允许查询此服务')
        result=subprocess.run(['systemctl','is-active','--quiet',name],timeout=5,check=False)
        if result.returncode not in (0,3):raise RuntimeError('无法查询服务状态：'+name)
        return result.returncode==0

    def start(self,name):
        if name not in ALLOWED:raise ValueError('不允许启动此服务')
        if self.active(name):return False
        try:subprocess.run(['sudo','-n','systemctl','start',name],timeout=20,check=True,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as error:
            raise RuntimeError('输入服务启动失败或无非交互授权：'+name) from error
        if not self.active(name):raise RuntimeError('输入服务未保持运行：'+name)
        return True
