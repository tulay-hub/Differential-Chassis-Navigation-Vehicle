"""Supervised multi-waypoint routes built from the same straight-line point tracker."""
import math
from .point_goal import PointGoal

MAX_ROUTE_POINTS=20
MAX_ROUTE_LOOPS=20


def validate_route(points,loops,odom,max_distance,tolerance):
    if not isinstance(points,list) or not 1<=len(points)<=MAX_ROUTE_POINTS:
        raise ValueError("路线需包含1至20个点")
    if isinstance(loops,bool) or not isinstance(loops,int) or not 0<=loops<=MAX_ROUTE_LOOPS:
        raise ValueError("循环次数需为0至20的整数；0表示持续循环")
    result=[]
    for point in points:
        if not isinstance(point,dict) or set(point) not in ({"x_m","y_m"},{"x_m","y_m","yaw_rad"}):
            raise ValueError("路线点格式无效")
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in point.values()):
            raise ValueError("路线坐标和朝向需为有限数字")
        if "yaw_rad" in point and abs(point["yaw_rad"])>math.pi+1e-9:
            raise ValueError("路线到点朝向需在-180至180度之间")
        result.append(dict(point))
    previous=odom
    for point in result:
        if math.hypot(point["x_m"]-previous["x_m"],point["y_m"]-previous["y_m"])>max_distance+1e-9:
            raise ValueError("路线起始段及相邻点间距不能超过"+str(max_distance)+"米")
        previous=point
    if loops!=1:
        if len(result)<2 or max(math.hypot(p["x_m"]-result[0]["x_m"],p["y_m"]-result[0]["y_m"]) for p in result)<=2*tolerance:
            raise ValueError("循环路线至少需要两个不同位置的点")
        if math.hypot(result[-1]["x_m"]-result[0]["x_m"],result[-1]["y_m"]-result[0]["y_m"])>max_distance+1e-9:
            raise ValueError("循环闭合段不能超过"+str(max_distance)+"米")
    return result


class RouteGoal:
    def __init__(self,odom,points,loops,speed,config,now,acceleration):
        self.points,self.loops,self.speed,self.config,self.acceleration=points,loops,speed,config,acceleration
        self.index=0;self.completed_laps=0;self.completed=False
        self.finished_cross_track_max=0.0
        self.current=PointGoal(odom,points[0],speed,config,now,acceleration)
        self.timeout_s=None if loops==0 else config["max_timeout_s"]*len(points)*loops

    @property
    def route_progress(self):
        lap=self.completed_laps if self.completed else self.completed_laps+1
        return {"index":self.index+1,"total":len(self.points),"lap":lap,"loops":self.loops}

    @property
    def max_cross_track_m(self):
        return max(self.finished_cross_track_max,self.current.max_cross_track_m)

    def __getattr__(self,name):
        if name in ("phase","distance","final_yaw","final_heading_error","heading_error",
                    "target","cross_track_m","path_start","path_end","line_heading_error_rad","drive_sign"):
            return getattr(self.current,name)
        raise AttributeError(name)

    def step(self,odom,now):
        if self.completed:return 0.0,0.0,True
        # Skip satisfied points without sending a zero-velocity command that would
        # terminate the underlying lease; route validation prevents empty infinite loops.
        for _ in range(len(self.points)+1):
            v,w,done=self.current.step(odom,now)
            if not done:return v,w,False
            self.finished_cross_track_max=max(self.finished_cross_track_max,self.current.max_cross_track_m)
            if self.index==len(self.points)-1:
                self.completed_laps+=1
                if self.loops and self.completed_laps>=self.loops:
                    self.completed=True
                    return 0.0,0.0,True
                self.index=0
            else:self.index+=1
            self.current=PointGoal(odom,self.points[self.index],self.speed,self.config,now,self.acceleration)
        raise ValueError("路线点没有有效位移，已取消路线")
