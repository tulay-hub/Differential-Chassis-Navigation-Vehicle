"""Versioned public API description and health projection; no hardware I/O."""
import math
import time

API_VERSION='1.0.0'
CONTROL_OPERATIONS=('acquire','command','release','stop','estop','reset','point_start','point_heartbeat')


def canonical_path(path):
    """V1 shares the established ownership, authentication and motion handlers."""
    aliases={'/api/v1/session':'/api/session','/api/v1/login':'/api/login',
             '/api/v1/logout':'/api/logout','/api/v1/status':'/api/status',
             '/api/v1/network':'/api/network'}
    if path in aliases:return aliases[path]
    prefix='/api/v1/control/'
    if path.startswith(prefix) and path[len(prefix):] in CONTROL_OPERATIONS:
        return '/api/control/'+path[len(prefix):]
    return path


def capabilities(metadata):
    return {'api_version':API_VERSION,'robot_type':'differential_drive',
        'authentication':{'type':'session_cookie','login':'/api/v1/login',
                          'write_protection':'csrf_in_json_body','session_ttl_s':14400},
        'telemetry':{'snapshot':'/api/v1/status','stream':'/api/v1/events',
                     'transport':'server_sent_events','maximum_hz':10,'max_streams':4},
        'motion':{'actions':['forward','backward','spin_left','spin_right','arc_left','arc_right'],
                  'exclusive_owner':True,'challenge_required':True,'automatic_replay':False,
                  'manual_sequence_supported':metadata.get('manual_sequence_supported',False),
                  'limits':metadata['limits'],'max_timed_motion_s':metadata['max_timed_motion_s']},
        'navigation':{'web_goal_mode':'wheel_odometry','coordinate_frame':'wheel_odometry_local',
                      'odometry_source':'base_controller_encoder_ipc',
                      'obstacle_avoidance':False,'map_navigation_api':False,'map_view_api':True,
                      'position_only_reverse':True,'max_route_points':metadata['max_route_points'],
                      'note':'网页目标属于底盘编码器局部坐标，不应直接使用融合后的 ROS /odom 或 map 坐标'},
        'map_workspace':{'catalog':'/api/v1/maps','versioned_editing':True,'waypoints':True,'task_drafts':True,'task_execution':False},
        'openapi':'/api/v1/openapi.json'}


def health(snapshot):
    status=snapshot['status'];age=status.get('feedback_age_s');web_age=status.get('web_age_s')
    def fresh(value,limit):return isinstance(value,(int,float)) and math.isfinite(value) and 0<=value<=limit
    checks=[{'id':'base_connection','label':'底盘连接','ok':status.get('state')!='OFFLINE'},
            {'id':'feedback_fresh','label':'驱动器反馈新鲜度','ok':fresh(age,.3),'age_s':age},
            {'id':'web_cache_fresh','label':'网页状态采集','ok':fresh(web_age,.5),'age_s':web_age},
            {'id':'fault_clear','label':'底盘故障与急停状态','ok':status.get('state') not in ('FAULT','ESTOP','OFFLINE')}]
    feedback=status.get('feedback') or {}
    return {'api_version':API_VERSION,'server_time_ms':time.time()*1000,
            'level':'ok' if all(row['ok'] for row in checks) else 'degraded',
            'state':status.get('state'),'reason':status.get('reason'),
            'control':{'owner':status.get('owner'),'mine':snapshot['mine'],
                       'allow_motion':bool(status.get('allow_motion'))},
            'checks':checks,'faults':{'left':feedback.get('fault_left_hex'),'right':feedback.get('fault_right_hex')},
            'navigation':{'mode':'wheel_odometry','obstacle_avoidance':False,
                          'geometry_ground_calibrated':bool(snapshot['metadata']['geometry'].get('geometry_ground_calibrated'))}}


def openapi_document():
    error={'description':'请求被拒绝或服务不可用','content':{'application/json':{'schema':{'$ref':'#/components/schemas/Error'}}}}
    def operation(summary,body=None,anonymous=False,response=None):
        item={'summary':summary,'security':[] if anonymous else [{'sessionCookie':[]}],
              'responses':{'200':{'description':'成功','content':{'application/json':{'schema':response or {'type':'object'}}}},
                           '400':error,'401':error,'403':error,'503':error}}
        if body:item['requestBody']={'required':True,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/'+body}}}}
        return item
    paths={
      '/api/v1/login':{'post':operation('登录并取得 Cookie 与 CSRF；不会使能底盘','Login',True)},
      '/api/v1/logout':{'post':operation('注销并释放本会话控制权','Csrf')},
      '/api/v1/session':{'get':operation('恢复会话、能力参数与时钟参考')},
      '/api/v1/status':{'get':operation('读取底盘、里程计、增量轨迹与本会话任务')},
      '/api/v1/health':{'get':operation('读取结构化健康和数据新鲜度')},
      '/api/v1/capabilities':{'get':operation('查询控制能力、导航边界与限制')},
      '/api/v1/network':{'get':operation('读取网络与已开放入口')},
      '/api/v1/openapi.json':{'get':operation('读取本接口定义')},
      '/api/v1/events':{'get':operation('只读状态流；不会延长控制或任务心跳')}}
    for path,summary in [('/api/v1/navigation/status','读取真实地图、位姿、扫描和导航阻塞原因；只读'),
                         ('/api/v1/navigation/pose','读取map坐标下的新鲜位姿，过期时返回null'),
                         ('/api/v1/maps/current','读取真实地图版本、原点、分辨率与尺寸'),
                         ('/api/v1/maps/current/image','读取指定地图版本的PNG图像')]:
        paths[path]={'get':operation(summary)}
    image=paths['/api/v1/maps/current/image']['get']
    image['parameters']=[{'name':'version','in':'query','schema':{'type':'string','pattern':'^[a-f0-9]{64}$'},'description':'地图版本；省略时使用当前地图'}]
    image['responses']['200']['content']={'image/png':{'schema':{'type':'string','format':'binary'}}}
    for path,summary in [('/api/v1/maps','地图列表'),('/api/v1/maps/{map_id}','保存地图的元数据'),
                         ('/api/v1/maps/{map_id}/image','保存地图图像'),('/api/v1/maps/{map_id}/export','导出PNG/YAML及工作区ZIP'),
                         ('/api/v1/maps/{map_id}/waypoints','地图点位列表'),('/api/v1/maps/{map_id}/tasks','地图任务草稿列表'),
                         ('/api/v1/mapping/status','现有SLAM建图服务状态；不会启动第二个SLAM'),
                         ('/api/v1/navigation/pointcloud','底盘坐标系降采样XYZ点云')]:
        paths[path]={'get':operation(summary)}
        if '{map_id}' in path:paths[path]['get']['parameters']=[{'name':'map_id','in':'path','required':True,'schema':{'type':'string','pattern':'^[a-f0-9]{32}$'}}]
    for resource,mime in [('image','image/png'),('export','application/zip')]:
        paths['/api/v1/maps/{map_id}/'+resource]['get']['responses']['200']['content']={mime:{'schema':{'type':'string','format':'binary'}}}
    for path in ['/api/v1/maps/{map_id}','/api/v1/maps/{map_id}/image']:
        paths[path]['get']['parameters'].append({'name':'revision','in':'query','schema':{'type':'integer','minimum':1},'description':'省略时读取最新版本'})
    paths['/api/v1/status']['get']['parameters']=[{'name':'since','in':'query','schema':{'type':'integer','minimum':0,'default':0},'description':'最后收到的轨迹序号'}]
    events=paths['/api/v1/events']['get'];events['responses']['200']['content']={'text/event-stream':{'schema':{'type':'string'}}}
    events['responses']['429']=error
    events['description']='event: status；data 为 status 接口数据及 sent_at_ms。每会话最多1条流、全服务最多4条。断流只重连读状态，运动不得自动恢复。'
    schemas={'Error':{'type':'object','properties':{'error':{'type':'string'}}},
      'Login':{'type':'object','required':['username','password'],'properties':{'username':{'type':'string'},'password':{'type':'string','format':'password'}}},
      'Csrf':{'type':'object','required':['csrf'],'properties':{'csrf':{'type':'string'}}},
      'Target':{'type':'object','required':['x_m','y_m'],'additionalProperties':False,
                'description':'底盘编码器局部坐标，单位米/弧度；不可直接填入融合后的 ROS /odom 或 map 坐标',
                'properties':{'x_m':{'type':'number'},'y_m':{'type':'number'},'yaw_rad':{'type':'number','minimum':-math.pi,'maximum':math.pi}}}}
    def body(name,required,properties):
        schemas[name]={'type':'object','required':['csrf']+required,'properties':{'csrf':{'type':'string'},**properties}}
    body('MapSnapshot',['name','source_version'],{'name':{'type':'string','maxLength':80},'source_version':{'type':'string'},'source_map_id':{'type':'string'},'request_id':{'type':'string'}})
    body('MapEdits',['expected_revision','strokes'],{'expected_revision':{'type':'integer','minimum':1},'strokes':{'type':'array','maxItems':100,'items':{'type':'object','required':['x_m','y_m','radius_m','kind'],'properties':{'x_m':{'type':'number'},'y_m':{'type':'number'},'radius_m':{'type':'number','minimum':.01,'maximum':1},'kind':{'type':'string','enum':['occupied','free','unknown']}}}}})
    body('MapRename',['name'],{'name':{'type':'string','maxLength':80}})
    body('Waypoint',['map_id','map_revision','name','x_m','y_m'],{'id':{'type':'string'},'map_id':{'type':'string'},'map_revision':{'type':'integer'},'name':{'type':'string'},'x_m':{'type':'number'},'y_m':{'type':'number'},'yaw_rad':{'type':'number','nullable':True},'kind':{'type':'string','enum':['navigation','station','charge']}})
    body('TaskDraft',['map_id','map_revision','name','waypoint_ids'],{'id':{'type':'string'},'map_id':{'type':'string'},'map_revision':{'type':'integer'},'name':{'type':'string'},'waypoint_ids':{'type':'array','maxItems':20,'items':{'type':'string'}},'loops':{'type':'integer','minimum':0,'maximum':20}})
    body('ArchiveWaypoint',['map_id'],{'map_id':{'type':'string'}})
    paths['/api/v1/waypoints/{waypoint_id}/archive']={'post':operation('可恢复地移除点位；引用该点的任务需复核','ArchiveWaypoint')}
    paths['/api/v1/waypoints/{waypoint_id}/archive']['post']['parameters']=[{'name':'waypoint_id','in':'path','required':True,'schema':{'type':'string','pattern':'^[a-f0-9]{32}$'}}]
    for path,title,schema in [('/api/v1/maps','保存当前地图副本；不切换机器人定位','MapSnapshot'),
                              ('/api/v1/maps/{map_id}/edits','保存栅格编辑为新版本；旧版保留','MapEdits'),
                              ('/api/v1/maps/{map_id}/rename','地图重命名','MapRename'),
                              ('/api/v1/waypoints','创建或更新地图点位；不会运动','Waypoint'),
                              ('/api/v1/tasks','创建或更新任务草稿；不会执行','TaskDraft')]:
        paths.setdefault(path,{})['post']=operation(title,schema)
        paths[path]['post']['responses']['409']=error
        if '{map_id}' in path:paths[path]['post']['parameters']=[{'name':'map_id','in':'path','required':True,'schema':{'type':'string','pattern':'^[a-f0-9]{32}$'}}]
    body('Acquire',[],{'duration_s':{'type':'number','minimum':.2,'maximum':10},'target':{'$ref':'#/components/schemas/Target'},
        'route':{'type':'array','items':{'$ref':'#/components/schemas/Target'},'maxItems':20},
        'loops':{'type':'integer','minimum':0,'maximum':20},'supervision_timeout_s':{'type':'number','minimum':.5,'maximum':30},
        'manual_sequence':{'type':'boolean','description':'手动/定时控制可选的有序命令协议'}})
    schemas['Acquire']['description']='duration_s、target、route 互斥。manual_sequence 只用于手动/定时控制。waiting=true 时未取得租约；需等停车后重新申请。'
    profile={k:{'type':'number','minimum':0,'exclusiveMinimum':True} for k in ('linear_mps','angular_radps','linear_accel_mps2','angular_accel_radps2')}
    body('Command',['lease','token','action',*profile],{'lease':{'type':'string'},'token':{'type':'string'},
        'action':{'type':'string','enum':['forward','backward','spin_left','spin_right','arc_left','arc_right']},
        'sequence':{'type':'integer','minimum':0,'description':'有序手动协议必填，逐次递增'},**profile})
    schemas['Command']['description']='默认协议每次成功返回新的单次 token；有序手动协议使用租约 token 和递增 sequence，重复或乱序消息不续期。许可250ms过期；速度与加速度上限查询 session.metadata。'
    body('Release',['lease'],{'lease':{'type':'string'}})
    body('PointHeartbeat',['lease','goal_token','sequence'],{'lease':{'type':'string'},'goal_token':{'type':'string'},'sequence':{'type':'integer','minimum':0}})
    body('PointStart',['lease','goal_token','sequence',*profile],{**schemas['PointHeartbeat']['properties'],**profile})
    for op,title,schema in [('acquire','申请互斥控制许可','Acquire'),('command','发送一次六方向运动指令','Command'),
        ('release','释放本会话许可并停车','Release'),('stop','请求全局停车','Csrf'),('estop','锁定软件急停','Csrf'),
        ('reset','明确解除软件锁定；不自动运动','Csrf'),('point_start','启动已申请的选点或路线','PointStart'),
        ('point_heartbeat','续期任务监督；序号必须递增','PointHeartbeat')]:
        paths['/api/v1/control/'+op]={'post':operation(title,schema)}
    schemas['Odometry']={'type':'object','properties':{key:{'type':'number','description':unit} for key,unit in
        [('x_m','米'),('y_m','米'),('yaw_rad','弧度'),('linear_mps','米/秒'),('angular_radps','弧度/秒'),('distance_total_m','米')]}}
    schemas['BaseStatus']={'type':'object','properties':{
        'state':{'type':'string','enum':['DISABLED','RUNNING','STOPPING','FAULT','ESTOP','OFFLINE']},
        'reason':{'type':'string'},'enabled':{'type':'boolean'},'owner':{'type':'string','nullable':True},
        'feedback_age_s':{'type':'number','nullable':True,'description':'距最近一次有效驱动器反馈经过的秒数'},
        'web_age_s':{'type':'number','description':'网页缓存年龄，秒'},'odometry':{'$ref':'#/components/schemas/Odometry'},
        'physical_target_rpm':{'type':'array','items':{'type':'number'},'description':'物理左右轮目标 RPM'},
        'physical_feedback_rpm':{'type':'array','items':{'type':'number'},'description':'物理左右轮反馈 RPM'}}}
    schemas['Snapshot']={'type':'object','properties':{'status':{'$ref':'#/components/schemas/BaseStatus'},
        'mine':{'type':'boolean'},'sequence':{'type':'integer'},'trail_reset':{'type':'boolean'},
        'trail':{'type':'array','items':{'type':'array','minItems':4,'maxItems':4,'items':{'type':'number'}},'description':'每点 [序号,x_m,y_m,yaw_rad]'},
        'point':{'type':'object','nullable':True},'metadata':{'type':'object'},'server_time_ms':{'type':'number'}}}
    paths['/api/v1/status']['get']['responses']['200']['content']['application/json']['schema']={'$ref':'#/components/schemas/Snapshot'}
    return {'openapi':'3.0.3','info':{'title':'灵心 tulay 底盘 API','version':API_VERSION,
        'description':'局域网接口。写请求需要会话 Cookie 与 JSON csrf；遥控需要互斥租约及令牌。网页选点为编码器局部坐标直达，无障碍规划。'},
        'servers':[{'url':'/'}],'paths':paths,'components':{'securitySchemes':{'sessionCookie':{'type':'apiKey','in':'cookie','name':'car_session'}},'schemas':schemas}}
