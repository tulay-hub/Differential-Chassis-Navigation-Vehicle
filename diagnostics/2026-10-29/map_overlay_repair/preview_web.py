"""Private preview entrypoint: no production gateway socket or interlock files."""
from pathlib import Path
import sys

root=Path(__file__).resolve().parents[3];sys.path.insert(0,str(root))
from car_base import web_server
from car_base.h7_motion_interlock import MotionInterlock


class PreviewGateway:
    def __init__(self,interlock):self.interlock=interlock
    def call(self,operation,value=None):
        if operation=='status':
            return {'mode':'IDLE','active_map':None,'active_job':None,'operation_job':None,
                'control_epoch':self.interlock.read()['epoch'],'localization':{},
                'managed_processes':{'mapping':False,'localization':False,'navigation':False},
                'readiness':{'inputs_ready':True,'map_loaded':False,'localization_initialized':False,
                    'localization_converged':False,'navigation_nodes_active':False,'can_send_goal':False,
                    'reasons':['模拟环境：不启动真实 ROS 导航']}}
        if operation=='activity':return {'active_job':None,'operation_job':None,'unresolved':False}
        if operation in ('manual_control','cancel'):return {'accepted':True}
        return {'state':'REJECTED','reason':'模拟环境：只验证网页与模拟编码器，不启动 ROS 服务'}


class PreviewApp(web_server.WebApp):
    def __init__(self,cfg,*args,**kwargs):
        super().__init__(cfg,*args,**kwargs)
        self.motion_interlock=MotionInterlock(Path(cfg['socket']).parent/'private-nav-runtime')
        self.gateway=PreviewGateway(self.motion_interlock)


web_server.WebApp=PreviewApp
web_server.main()
