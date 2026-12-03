"""Response models shared by the downloadable contract and the API examples."""
def complete_responses(paths, schemas):
    s = {'type': 'string'}
    n = {'type': 'number'}
    i = {'type': 'integer'}
    b = {'type': 'boolean'}
    flex = {'type': 'object', 'additionalProperties': True}
    def obj(**fields):
        return {'type': 'object', 'properties': fields}
    def arr(item):
        return {'type': 'array', 'items': item}
    def ref(name):
        return {'$ref': '#/components/schemas/' + name}
    def nullable(schema):
        return {**schema, 'nullable': True}
    def enum(*values):
        return {'type':'string', 'enum': list(values)}
    age = {**nullable(n), 'description':'距该路采样的秒数；未知时为 null'}
    job = obj(job_id=s, kind=s, state=s, reason=s, request_id=s, created_at=n, finished_at=n,
              point_index=i, point_count=i, target_name=s, lap=i, feedback=flex, stop_context=flex)
    meta = obj(id=s, name=s, revision=i, version=s, frame_id=s, width=i, height=i,
               resolution_m=n, origin=obj(x_m=n,y_m=n,yaw_rad=n), image_url=s)
    point = obj(id=s,map_id=s,name=s,x=n,y=n,yaw=nullable(n),kind=s,edit_token=s)
    readiness = obj(inputs_ready=b,map_loaded=b,localization_converged=b,navigation_nodes_active=b,
                    can_send_goal=b,reasons=arr(s))
    gateway = obj(available=b,mode=s,control_epoch=nullable(i),operation_job=nullable(s),
                  active_job=nullable(s),active_map=nullable(flex),readiness=readiness)
    sensor = obj(id=s,label=s,channel=i,state=enum('ok','no_echo','interference','timeout','error','invalid','offline','stale','waiting'),
                 raw=nullable(i),distance_cm_estimate={**nullable(n),'description':'仅有效时按毫米原始值换算的估算厘米值'},age_s=age)
    safety = obj(state=enum('stopped','blocked','idle','passing','slowdown','unknown','unavailable'),
                 reason=s, age_s=age,output=nullable(arr(n)))
    pose = obj(x_m=n,y_m=n,yaw_rad=n,frame_id=s,age_s=age)
    schemas.update(JobResult=job, MapInfo=meta, StoredWaypoint=point,
                   UltrasonicReading=sensor, GatewayStatus=gateway)
    schemas['Error']['properties']['code'] = {**s,'description':'部分错误附带的机器可读代码'}
    settings = obj(router_name=s,router_admin_ip=s,router_ssid_24g=s,router_ssid_5g=s,
                   router_mode=enum('repeater','wisp','wired_ap'))
    schemas['NetworkSettings'] = {**settings,'required':['csrf',*settings['properties']],
                                  'properties':{'csrf':s,**settings['properties']}}
    schemas['NetworkAccess'] = {'oneOf':[
        {**obj(csrf=s,interface_macs=arr(s)), 'required':['csrf','interface_macs']},
        {**obj(csrf=s,action=enum('add','remove'),address=s), 'required':['csrf','action','address']}]}
    schemas['NetworkAccess']['example'] = {'csrf':'<登录响应的 csrf>', 'action':'add', 'address':'192.0.2.10'}
    paths['/api/v1/network/access']['post']['description'] = 'address 使用网络查询返回的本机接口地址。示例地址需替换。'
    def bind(method, suffixes, schema):
        for suffix in suffixes.split():
            operation = paths['/api/v1/'+suffix][method]
            operation['responses']['200']['content']={'application/json':{'schema':schema}}
    bind('post','login',obj(csrf=s,metadata=flex,server_time_ms=n))
    bind('get','session',obj(csrf=s,metadata=flex,server_time_ms=n))
    bind('post','logout control/release',{'type':'object','maxProperties':0})
    bind('get','health',obj(api_version=s,state=s,level=s,reason=s,server_time_ms=n,checks=arr(obj(id=s,label=s,ok=b,age_s=age)),control=flex,faults=flex,navigation=flex))
    bind('get','ultrasonic',obj(state=enum('online','offline','degraded','stale'),message=s,unit=s,unit_confirmed=b,sensors=arr(ref('UltrasonicReading'))))
    bind('get','diagnostics/status',obj(version=s,build=s,available=b,localization=obj(available=b,age_s=age,confirmed=b,odom_source=s),
         perception=arr(obj(id=s,label=s,age_s=age,state=s)),speed_protection=safety,
         control=obj(mode=s,owner=nullable(s),base_state=s),navigation=obj(active_job=nullable(s),state=nullable(s),ready=b,reasons=arr(s),point_index=nullable(i),point_count=nullable(i),target_name=nullable(s))))
    bind('get','network/router-wifi',obj(available=b,age_s=age,message=s,radios=arr(obj(band=s,ssid=s,password={**s,'format':'password'}))))
    bind('get','capabilities',obj(api_version=s,robot_type=s,authentication=flex,telemetry=flex,motion=flex,navigation=flex,map_workspace=flex,openapi=s))
    bind('get','network',obj(available=b,interfaces=arr(obj(name=s,addresses=arr(s),role=s,connected=b)),access=flex,router=flex,hotspot=flex,upstream=flex,primary_url=s))
    bind('post','network/settings',obj(settings=settings))
    bind('post','network/access',obj(interface_macs=arr(s),pending=b))
    bind('get','openapi.json',obj(openapi=s,info=flex,paths=flex,components=flex))
    bind('get','navigation/status',obj(available=b,frame_id=s,map=nullable(meta),pose=nullable(pose),scan=nullable(flex),checks=arr(flex),gateway=gateway,data_ready=b,navigation_ready=b,reasons=arr(s)))
    bind('get','navigation/pose',obj(available=b,frame_id=s,pose=nullable(pose),reasons=arr(s)))
    bind('get','maps/current',obj(available=b,bridge_fresh=b,map=nullable(meta)))
    bind('get','navigation/readiness',ref('GatewayStatus'))
    bind('get','jobs/{job_id} navigation/goals/{job_id}',ref('JobResult'))
    bind('get','navigation/runs',obj(runs=arr(ref('JobResult')),next_cursor=nullable(s)))
    bind('get','navigation/runs/{job_id}',obj(job=ref('JobResult'),events=arr(obj(event_id=i,at_s=n,state=s,reason=s)),events_truncated=b))
    bind('get','navigation/log',obj(available=b,source=s,text=s,truncated=b,updated_at_s=n))
    bind('get','maps maps/archived',obj(maps=arr(ref('MapInfo'))))
    bind('get','maps/{map_id}',obj(map=ref('MapInfo')))
    bind('get','maps/importable',obj(maps=arr(s)))
    bind('get','maps/{map_id}/waypoints',obj(waypoints=arr(ref('StoredWaypoint'))))
    bind('get','maps/{map_id}/tasks',obj(tasks=arr(obj(id=s,map_id=s,map_revision=i,name=s,loops=i,waypoint_ids=arr(s),steps=arr(flex),needs_review=b))))
    bind('get','mapping/status',obj(running=b,data_ready=b,reasons=arr(s),managed=b))
    bind('get','navigation/pointcloud',obj(available=b,points=arr(arr(n)),frame_id=s,age_s=age,decimated=b,reason=s))
    capture = obj(id=s,captured_at_s=n,map=ref('MapInfo'),image_url=s)
    bind('get','mapping/captures/latest',obj(capture=nullable(capture)))
    bind('post','mapping/capture',obj(capture=capture))
    bind('post','maps maps/import maps/{map_id}/edits maps/{map_id}/rename maps/{map_id}/restore',obj(map=ref('MapInfo'),warning=s))
    bind('post','maps/{map_id}/archive tasks/{task_id}/archive',obj(id=s,archived=b,recoverable=b))
    bind('post','tasks/{task_id}/restore',obj(id=s,restored=b))
    bind('post','waypoints/{waypoint_id}/archive',obj(archived=b))
    bind('post','waypoints',obj(waypoint=ref('StoredWaypoint')))
    bind('post','tasks',obj(task_id=s,execution_enabled=b))
    bind('post','localization/nomotion-update navigation/goals/{job_id}/heartbeat navigation/tasks/{job_id}/continue',obj(accepted=b,duplicate=b))
    bind('post','localization/confirm',obj(confirmed=b))
    bind('post','control/stop control/estop control/reset navigation/goals/{job_id}/cancel',obj(status=ref('BaseStatus'),navigation_cancel_requested=b))
    bind('post','control/acquire',obj(lease=s,token=s,waiting=b,status=ref('BaseStatus'),goal_token=s,manual_sequence=b,recovery_epoch=i))
    bind('post','control/command',obj(accepted=b,token=s,status=ref('BaseStatus'),sequence=i))
    bind('post','control/point_start control/point_heartbeat',obj(point=obj(state=s,phase=s,distance_m=n),status=ref('BaseStatus'),sequence=i))
    for method_map in paths.values():
        for op in method_map.values():
            if '202' in op['responses']:
                result = {'application/json':{'schema':ref('JobResult')}}
                op['responses']['202']['content'] = result
                op['responses']['200']['content'] = result
    paths['/api/v1/mapping/captures/{capture_id}/image']['get']['responses']['200']['content'] = {
        'image/png':{'schema':{'type':'string','format':'binary'}}}
    for method_map in paths.values():
        for op in method_map.values():
            if 'requestBody' in op:
                op['responses']['415'] = op['responses']['400'].copy()
                op['responses']['415']['description'] = '请求体需使用 application/json'
    # Coherent examples for multi-state responses. Each one describes a single outcome.
    demos = {
        'diagnostics/status': {'available':True, 'version':'1.0.2', 'speed_protection':{
            'state':'stopped', 'reason':'obstacle_in_braking_trajectory', 'age_s':0.08, 'output':[0,0,0]}},
        'navigation/log': {'available':True, 'source':'navigation.log', 'text':'[INFO] Navigation started', 'truncated':False},
        'navigation/runs': {'runs':[{'job_id':'job-'+'1'*32, 'kind':'navigate','state':'SUCCEEDED',
                                     'created_at':1700000000,'finished_at':1700000012}], 'next_cursor':None},
        'navigation/runs/{job_id}': {'job':{'job_id':'job-'+'1'*32,'kind':'navigate','state':'SUCCEEDED'},
                                     'events':[], 'events_truncated':False},
        'network/router-wifi': {'available':False, 'message':'路由器 Wi-Fi 信息暂不可读取', 'radios':[]},
    }
    for suffix, example in demos.items():
        paths['/api/v1/'+suffix]['get']['responses']['200']['content']['application/json']['example'] = example
