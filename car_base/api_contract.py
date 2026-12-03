"""Versioned public API description and health projection; no hardware I/O."""
from .api_responses import complete_responses
import math
import time

API_VERSION='1.0.0'
CONTROL_OPERATIONS=('acquire','command','release','stop','estop','reset','point_start','point_heartbeat')


def canonical_path(path):
    """V1 shares the established ownership, authentication and motion handlers."""
    aliases={'/api/v1/session':'/api/session','/api/v1/login':'/api/login',
             '/api/v1/logout':'/api/logout','/api/v1/status':'/api/status',
             '/api/v1/network':'/api/network', '/api/v1/network/settings':'/api/network/settings',
             '/api/v1/network/access':'/api/network/access'}
    if path in aliases:return aliases[path]
    prefix='/api/v1/control/'
    if path.startswith(prefix) and path[len(prefix):] in CONTROL_OPERATIONS:
        return '/api/control/'+path[len(prefix):]
    return path


def capabilities(metadata,gateway_available=False):
    return {'api_version':API_VERSION,'robot_type':'differential_drive',
        'authentication':{'type':'session_cookie','login':'/api/v1/login',
                          'write_protection':'csrf_in_json_body','session_ttl_s':14400},
        'telemetry':{'snapshot':'/api/v1/status','stream':'/api/v1/events',
                     'transport':'server_sent_events','maximum_hz':10,'max_streams':4},
        'motion':{'actions':['forward','backward','spin_left','spin_right','arc_left','arc_right'],
                  'exclusive_owner':True,'challenge_required':True,'automatic_replay':False,
                  'manual_sequence_supported':metadata.get('manual_sequence_supported',False),
                  'manual_hold_recovery_supported':metadata.get('manual_hold_recovery_supported',False),
                  'limits':metadata['limits'],'max_timed_motion_s':metadata['max_timed_motion_s']},
        'navigation':{'web_goal_mode':'nav2_map_frame','coordinate_frame':'map',
                      'odometry_source':'raw_encoder_odom',
                      'obstacle_avoidance':False,'map_navigation_api':True,'map_navigation_gateway_available':bool(gateway_available),
                      'map_goal_mode':'nav2_map_frame','map_view_api':True,
                      'position_only_reverse':False,'max_route_points':metadata['max_route_points'],
                      'legacy_point_control':{'mode':'wheel_odometry','coordinate_frame':'wheel_odometry_local',
                                              'odometry_source':'base_controller_encoder_ipc','position_only_reverse':True},
                      'position_only_goal':True,
                      'note':'网页任务附地图 ID 和版本；朝向省略或为 null 时只到位置。手动到点使用独立的编码器直达接口。'},
        'map_workspace':{'catalog':'/api/v1/maps','versioned_editing':True,'waypoints':True,'task_drafts':True,
                         'task_execution_api':True,'task_execution_available':bool(gateway_available),
                         'recoverable_delete':True,'unique_names':{'maps':'robot','tasks':'map'}},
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
      '/api/v1/ultrasonic':{'get':operation('只读六路超声波快照；距离单位未经探头读回确认')},
      '/api/v1/diagnostics/status':{'get':operation('只读定位、感知、速度保护、控制权与导航状态')},
      '/api/v1/network/router-wifi':{'get':operation('登录后读取当前路由器的双频 Wi-Fi 名称和密码')},
      '/api/v1/capabilities':{'get':operation('查询控制能力、导航边界与限制')},
      '/api/v1/network':{'get':operation('读取网络与已开放入口')},
      '/api/v1/network/settings':{'post':operation('保存路由器手工记录','NetworkSettings')},
      '/api/v1/network/access':{'post':operation('修改开放的本机监听地址或跟随的网卡','NetworkAccess')},
      '/api/v1/openapi.json':{'get':operation('读取本接口定义')},
      '/api/v1/events':{'get':operation('只读状态流；不会延长控制或任务心跳')}}
    for path,summary in [('/api/v1/navigation/status','读取真实地图、位姿、扫描和导航阻塞原因；只读'),
                         ('/api/v1/navigation/pose','读取map坐标下的新鲜位姿，过期时返回null'),
                         ('/api/v1/maps/current','读取真实地图版本、原点、分辨率与尺寸'),
                         ('/api/v1/maps/current/image','读取指定地图版本的PNG图像')]:
        paths[path]={'get':operation(summary)}
    for path,summary in [('/api/v1/navigation/readiness','读取网关、地图身份和分项导航就绪状态'),
                         ('/api/v1/jobs/{job_id}','读取持久化任务状态与结果'),
                         ('/api/v1/navigation/goals/{job_id}','读取地图导航动作反馈及终态')]:
        paths[path]={'get':operation(summary)}
        if '{job_id}' in path:paths[path]['get']['parameters']=[{'name':'job_id','in':'path','required':True,'schema':{'type':'string','pattern':'^job-[a-f0-9]{32}$'}}]
    paths['/api/v1/navigation/runs']={'get':operation('分页读取持久化导航任务记录；只读')}
    paths['/api/v1/navigation/runs']['get']['parameters']=[{'name':'limit','in':'query','schema':{'type':'integer','minimum':1,'maximum':50,'default':20}},{'name':'cursor','in':'query','schema':{'type':'string'}},{'name':'map_id','in':'query','schema':{'type':'string'}}]
    paths['/api/v1/navigation/runs/{job_id}']={'get':operation('读取任务计划快照、到点/等待/放行事件及错误停止原因')}
    paths['/api/v1/navigation/runs/{job_id}']['get']['parameters']=[{'name':'job_id','in':'path','required':True,'schema':{'type':'string','pattern':'^job-[a-f0-9]{32}$'}}]
    paths['/api/v1/navigation/log']={'get':operation('读取固定 Nav2 日志尾部，最多64KiB/200行；只读')}
    image=paths['/api/v1/maps/current/image']['get']
    image['parameters']=[{'name':'version','in':'query','schema':{'type':'string','pattern':'^[a-f0-9]{64}$'},'description':'地图版本；省略时使用当前地图'}]
    paths['/api/v1/navigation/status']['get']['parameters']=[{'name':'scan_points','in':'query','schema':{'type':'integer','enum':[0,1],'default':1},'description':'0 只返回扫描年龄与点数；点坐标从 pointcloud 接口读取，避免重复传输'}]
    image['responses']['200']['content']={'image/png':{'schema':{'type':'string','format':'binary'}}}
    for path,summary in [('/api/v1/maps','地图列表'),('/api/v1/maps/{map_id}','保存地图的元数据'),
                         ('/api/v1/maps/importable','列出本机地图目录中可导入的 ROS YAML 地图'),
                         ('/api/v1/maps/{map_id}/image','保存地图图像'),('/api/v1/maps/{map_id}/export','导出PNG/YAML及工作区ZIP'),
                         ('/api/v1/maps/{map_id}/waypoints','地图点位列表'),('/api/v1/maps/{map_id}/tasks','地图任务草稿列表'),
                         ('/api/v1/mapping/status','现有SLAM建图服务状态；不会启动第二个SLAM'),
                         ('/api/v1/navigation/pointcloud','底盘坐标系降采样XYZ点云')]:
        paths[path]={'get':operation(summary)}
        if '{map_id}' in path:paths[path]['get']['parameters']=[{'name':'map_id','in':'path','required':True,'schema':{'type':'string','pattern':'^[a-f0-9]{32}$'}}]
    for resource,mime in [('image','image/png'),('export','application/zip')]:
        paths['/api/v1/maps/{map_id}/'+resource]['get']['responses']['200']['content']={mime:{'schema':{'type':'string','format':'binary'}}}
    paths['/api/v1/maps/archived']={'get':operation('列出回收站地图，原图像和版本保留')}
    paths['/api/v1/maps/{map_id}/tasks']['get']['parameters'].append({'name':'archived','in':'query','schema':{'type':'integer','enum':[0,1],'default':0},'description':'1 为已删除任务'})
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
    body('MapSnapshot',['name','source_version'],{'name':{'type':'string','maxLength':80},'source_version':{'type':'string'},'source_map_id':{'type':'string'},'source_capture_id':{'type':'string','description':'停止建图前保留的完整快照ID，与source_map_id互斥'},'request_id':{'type':'string'}})
    paths['/api/v1/mapping/capture']={'post':operation('固定当前真实地图为待命名快照；不停止建图或发送运动指令','Csrf')}
    paths['/api/v1/mapping/captures/latest']={'get':operation('读取最近一份尚未命名保存的建图快照')}
    paths['/api/v1/mapping/captures/{capture_id}/image']={'get':operation('读取固定建图快照的PNG图像')}
    paths['/api/v1/mapping/captures/{capture_id}/image']['get']['parameters']=[{'name':'capture_id','in':'path','required':True,'schema':{'type':'string','pattern':'^[a-f0-9]{32}$'}}]
    body('MapImport',['filename','request_id'],{'filename':{'type':'string','description':'已配置地图目录中的 YAML 文件名'},'name':{'type':'string'},'request_id':{'type':'string'}})
    paths['/api/v1/maps/import']={'post':operation('导入 ROS 三态地图副本并保留原文件','MapImport')}
    body('MapEdits',['expected_revision','strokes'],{'expected_revision':{'type':'integer','minimum':1},'strokes':{'type':'array','maxItems':100,'items':{'type':'object','required':['x_m','y_m','radius_m','kind'],'properties':{'x_m':{'type':'number'},'y_m':{'type':'number'},'radius_m':{'type':'number','minimum':.01,'maximum':1},'kind':{'type':'string','enum':['occupied','free','unknown']}}}}})
    body('MapRename',['name'],{'name':{'type':'string','maxLength':80}})
    body('Waypoint',['map_id','map_revision','name','x_m','y_m'],{'id':{'type':'string'},'map_id':{'type':'string'},'map_revision':{'type':'integer'},'name':{'type':'string'},'x_m':{'type':'number'},'y_m':{'type':'number'},'yaw_rad':{'type':'number','nullable':True},'kind':{'type':'string','enum':['navigation','station','charge']}})
    schemas['Waypoint']['properties'].update({
        'auto_name':{'type':'boolean','default':False,'description':'新建时由服务端事务内分配本地图唯一的任务点序号；请求重试应复用同一个id。'},
        'create_only':{'type':'boolean','default':False,'description':'只新建，已有同id且内容一致时幂等返回；不覆盖不同内容。'},
        'expected_edit_token':{'type':'string','description':'修改已有点位时必须使用上次读取返回的edit_token；冲突409，刷新后重新编辑。'}})
    body('TaskDraft',['map_id','map_revision','name','waypoint_ids'],{'id':{'type':'string'},'map_id':{'type':'string'},'map_revision':{'type':'integer'},'name':{'type':'string'},'waypoint_ids':{'type':'array','maxItems':20,'items':{'type':'string'}},'loops':{'type':'integer','minimum':0,'maximum':20,'description':'每圈按点位顺序执行；1–20 为圈数，0 为持续循环，受监督心跳及逐点超时保护'}})
    schemas['TaskDraft']['properties']['steps']={'type':'array','minItems':1,'maxItems':20,'description':'与waypoint_ids逐一对应；省略则到点直接继续','items':{'type':'object','required':['waypoint_id'],'properties':{'waypoint_id':{'type':'string'},'wait_s':{'type':'number','minimum':0,'maximum':3600,'default':0},'require_continue':{'type':'boolean','default':False}}}}
    body('ArchiveWaypoint',['map_id'],{'map_id':{'type':'string'}})
    body('ArchiveMap',['expected_revision'],{'expected_revision':{'type':'integer','minimum':1}})
    body('RestoreMap',[],{'name':{'type':'string','maxLength':80}})
    body('RestoreTask',['map_id'],{'map_id':{'type':'string'},'name':{'type':'string','maxLength':80}})
    for resource,operation_name,schema,title in [('maps','archive','ArchiveMap','将地图移入回收站'),('maps','restore','RestoreMap','恢复地图，可另设无冲突名称'),('tasks','archive','ArchiveWaypoint','将任务移入回收站'),('tasks','restore','RestoreTask','恢复任务，可另设无冲突名称')]:
        identity='map_id' if resource=='maps' else 'task_id';path='/api/v1/'+resource+'/{'+identity+'}/'+operation_name
        paths[path]={'post':operation(title,schema)}
        paths[path]['post']['parameters']=[{'name':identity,'in':'path','required':True,'schema':{'type':'string','pattern':'^[a-f0-9]{32}$'}}]
    map_identity={'map_id':{'type':'string','pattern':'^[a-f0-9]{32}$'},'map_revision':{'type':'integer','minimum':1}}
    req={'request_id':{'type':'string','minLength':8,'maxLength':80}}
    pose={'type':'object','required':['x_m','y_m','yaw_rad'],'properties':{'x_m':{'type':'number'},'y_m':{'type':'number'},'yaw_rad':{'type':'number','minimum':-math.pi,'maximum':math.pi}}}
    navigation_pose={'type':'object','required':['x_m','y_m'],'properties':{**pose['properties'],'yaw_rad':{'type':'number','minimum':-math.pi,'maximum':math.pi,'nullable':True,'description':'省略或 null 表示只到位置，不要求最终朝向'}}}
    body('H7Request',['request_id'],req)
    body('H7MappingStart',['request_id'],{**req,'reset':{'type':'boolean','default':False}})
    body('H7MapRequest',['request_id','map_id','map_revision'],{**req,**map_identity})
    body('H7PoseRequest',['request_id','map_id','map_revision','pose'],{**req,**map_identity,'pose':navigation_pose})
    body('H7InitialPose',['request_id','map_id','map_revision','pose'],{**req,**map_identity,'pose':pose,
        'std':{'type':'object','required':['x_m','y_m','yaw_rad'],'properties':{k:{'type':'number','minimum':.01,'maximum':2} for k in ('x_m','y_m','yaw_rad')}}})
    body('H7MapIdentity',['map_id','map_revision'],map_identity)
    body('H7Confirm',['map_id','map_revision','observed'],{**map_identity,'observed':{'type':'boolean','enum':[True]}})
    nav_limits={'supervision_timeout_s':{'type':'number','minimum':1,'maximum':60},
                'goal_timeout_s':{'type':'number','minimum':30,'maximum':3600,'default':600},
                'no_progress_timeout_s':{'type':'number','minimum':10,'maximum':600,'default':120}}
    body('H7GoalRequest',['request_id','map_id','map_revision','pose','control_epoch'],{**req,**map_identity,'pose':navigation_pose,'control_epoch':{'type':'integer'},**nav_limits})
    body('H7TaskRequest',['request_id','map_id','map_revision','task_id','control_epoch'],{**req,**map_identity,'task_id':{'type':'string'},'control_epoch':{'type':'integer'},**nav_limits})
    for path,title,schema in [('/api/v1/inputs/start','准备公共传感器输入','H7Request'),
        ('/api/v1/inputs/stop','停止受管理雷达输入，需先结束算法模式','H7Request'),
        ('/api/v1/platform/idle','结束定位和导航，保留传感器输入','H7Request'),('/api/v1/mapping/start','启动受管理建图','H7MappingStart'),
        ('/api/v1/mapping/stop','停止受管理建图','H7Request'),('/api/v1/localization/start','加载登记地图并启动定位','H7MapRequest'),
        ('/api/v1/localization/initial-pose','设置 map 坐标粗定位','H7InitialPose'),('/api/v1/localization/global','请求全局重定位','H7MapRequest'),
        ('/api/v1/navigation/start','启动受管理的 Nav2','H7MapRequest'),('/api/v1/navigation/preview','只规划 map 目标','H7PoseRequest'),
        ('/api/v1/navigation/goals','提交 Nav2 地图目标','H7GoalRequest'),('/api/v1/navigation/tasks','执行已保存地图任务','H7TaskRequest')]:
        paths[path]={'post':operation(title,schema)}
        paths[path]['post']['responses']['202']={'description':'任务已提交，通过 job_id 查询最终状态'}
    paths['/api/v1/navigation/tasks']['post']['description']='按保存的步骤与loops导航；到达成功后关闭该段速度授权，按步骤停留并可等待人工继续。等待期间保留监督；取消、故障或断线超时结束任务，不自动恢复运动。'
    body('H7Continue',['wait_token'],{'wait_token':{'type':'string','pattern':'^[a-f0-9]{32}$'}})
    paths['/api/v1/navigation/tasks/{job_id}/continue']={'post':operation('仅任务所属网页会话可放行当前人工等待步骤；重复令牌幂等','H7Continue')}
    paths['/api/v1/navigation/tasks/{job_id}/continue']['post']['parameters']=[{'name':'job_id','in':'path','required':True,'schema':{'type':'string','pattern':'^job-[a-f0-9]{32}$'}}]
    for path,title,schema in [('/api/v1/localization/nomotion-update','请求 AMCL 静止更新','H7MapIdentity'),('/api/v1/localization/confirm','人工核对实车位置并确认','H7Confirm'),
                       ('/api/v1/navigation/goals/{job_id}/heartbeat','刷新任务监督心跳','Csrf'),('/api/v1/navigation/goals/{job_id}/cancel','请求全局停车并撤销导航授权','Csrf')]:
        paths[path]={'post':operation(title,schema)}
        if '{job_id}' in path:paths[path]['post']['parameters']=[{'name':'job_id','in':'path','required':True,'schema':{'type':'string','pattern':'^job-[a-f0-9]{32}$'}}]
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
        'manual_sequence':{'type':'boolean','description':'手动/定时控制可选的有序命令协议'},
        'recovery_epoch':{'type':'integer','minimum':0,'description':'仅持续按住恢复时携带上次许可返回的代次；明确停车、复位或服务重启使其失效'},
        'recover_lease':{'type':'string','description':'持续按住恢复时携带原许可ID；仅同会话的该许可允许原子替换，不影响其他许可'}})
    schemas['Acquire']['description']='duration_s、target、route 互斥。普通按住手动控制可在允许接续的软停车期间申请新许可。定时和点选仍等待停稳；waiting=true时未取得许可。'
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
    complete_responses(paths, schemas)
    return {'openapi':'3.0.3','info':{'title':'灵心 tulay 底盘 API','version':API_VERSION,
        'description':'局域网接口。写请求需要会话 Cookie 与 JSON csrf；手动/里程计点动和地图 Nav2 使用独立互锁。实时保护状态见 /api/v1/diagnostics/status。'},
        'servers':[{'url':'/'}],'paths':paths,'components':{'securitySchemes':{'sessionCookie':{'type':'apiKey','in':'cookie','name':'car_session'}},'schemas':schemas}}
