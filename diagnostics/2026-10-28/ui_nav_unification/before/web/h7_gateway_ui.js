'use strict';
// Map-frame navigation is separate from the legacy encoder-odometry jog.
window.TulayH7={
  goal:null,path:null,pickingInitial:false,activeJob:null,heartbeatTimer:null,watchToken:0,identityKey:'',
  byId(id){return document.getElementById(id);},
  requestId(){return 'web_'+(globalThis.crypto?.randomUUID?.().replaceAll('-','') || Date.now().toString(36)+Math.random().toString(36).slice(2));},
  async attempt(fn){try{return await fn();}catch(error){toast(error.message);return null;}},
  mapIdentity(map=window.TulayNavigation?.savedMap){
    if(!map?.id || !Number.isInteger(map.revision))throw new Error('请先打开已保存的地图');
    return {map_id:map.id,map_revision:map.revision};
  },
  async current(map){
    const identity=this.mapIdentity(map),state=await api('/api/v1/navigation/readiness');
    if(!state.available)throw new Error('ROS 网关未连接');
    if(state.active_map?.map_id!==identity.map_id || state.active_map?.map_revision!==identity.map_revision || !state.readiness?.map_loaded)
      throw new Error('当前查看地图尚未加载为定位地图');
    return {identity,state};
  },
  update(gateway){
    const active=gateway?.active_map,key=active?active.map_id+':'+active.map_revision:'';
    if(key!==this.identityKey){this.identityKey=key;this.goal=null;this.path=null;this.pickingInitial=false;this.byId('h7GoalLabel').textContent='地图目标：尚未选择';}
    const r=gateway?.readiness;
    const alignment=gateway?.localization?.scan_alignment;
    this.byId('h7NavStatus').textContent=!gateway?.available?'ROS 网关未连接':r?.can_send_goal?'导航就绪 · '+(active?.name || '地图已加载'):
      (gateway.mode || '等待')+' · '+(r?.reasons?.join('；') || '正在检查');
    if(gateway?.available && alignment?.samples>=20)this.byId('h7NavStatus').textContent+=' · 扫描贴合 '+Math.round(alignment.ratio*100)+'%';
    this.byId('executeNavGoal').disabled=!this.goal || !r?.can_send_goal || Boolean(this.activeJob);
    this.byId('previewNavGoal').disabled=!this.goal || !r?.localization_converged || !r?.navigation_nodes_active || Boolean(this.activeJob);
    this.byId('cancelNavGoal').disabled=!this.activeJob && !gateway?.active_job;
  },
  async submit(path,data,motion=false){
    const result=await api(path,{...data,request_id:data.request_id || this.requestId()},{timeoutMs:2500});
    if(result.state==='REJECTED' || result.state==='FAILED')throw new Error(result.reason || '请求被拒绝');
    if(result.job_id){
      if(motion)this.startMonitoring(result.job_id);
      else this.watch(result.job_id,false,++this.watchToken);
      toast('已提交任务，等待 ROS 处理');
    }
    return result;
  },
  startMonitoring(id){
    this.activeJob=id;const token=++this.watchToken;this.beat(id);this.heartbeatTimer=setInterval(()=>this.beat(id),500);
    this.watch(id,true,token);
  },
  async beat(id){
    if(this.activeJob!==id || document.hidden)return;
    try{await api('/api/v1/navigation/goals/'+id+'/heartbeat',{}, {timeoutMs:1500});}catch(_){/* server deadline remains authoritative */}
  },
  async watch(id,motion,token){
    while(token===this.watchToken){
      try{
        const job=await api('/api/v1/jobs/'+id,null,{timeoutMs:1800});
        this.byId('h7NavStatus').textContent='任务 '+job.state+(job.feedback?.distance_remaining_m!==undefined?' · 剩余 '+job.feedback.distance_remaining_m.toFixed(2)+' m':'')+(job.reason?' · '+job.reason:'');
        if(['SUCCEEDED','CANCELED','ABORTED','FAILED','REJECTED'].includes(job.state)){
          if(motion && this.activeJob===id){clearInterval(this.heartbeatTimer);this.activeJob=null;}
          if(job.state==='SUCCEEDED' && job.kind==='preview' && job.result){
            const map=window.TulayNavigation?.savedMap;
            if(map?.id===job.result.map_id && map?.revision===job.result.map_revision){this.path=job.result.points;window.TulayDriveMap?.draw();}
          }
          toast(job.reason || (job.state==='SUCCEEDED'?'任务已完成':'任务结束：'+job.state));return job;
        }
      }catch(_){this.byId('h7NavStatus').textContent='任务连接延迟；导航监督超时后会停车';}
      await new Promise(resolve=>setTimeout(resolve,500));
    }
  },
  async mapping(reset){
    if(reset && !window.confirm('重新建图会结束当前由网页启动的 SLAM，请先保存需要保留的地图。继续吗？'))return;
    if(!window.TulayNavigation.showLiveMap())return;
    window.TulayMapManager.applyDriveSource();await this.submit('/api/v1/mapping/start',{reset});
  },
  async load(){
    const identity=this.mapIdentity();this.goal=null;this.path=null;
    await this.submit('/api/v1/localization/start',identity);
  },
  async navStart(){const {identity}=await this.current();await this.submit('/api/v1/navigation/start',identity);},
  async pickInitial(){await this.current();this.pickingInitial=true;toast('在地图上从实车位置按住，向车头方向拖动；确认数值后再设置粗定位');},
  setInitial(start,yaw){
    this.pickingInitial=false;this.byId('initialPoseX').value=start.x.toFixed(3);this.byId('initialPoseY').value=start.y.toFixed(3);
    this.byId('initialPoseYaw').value=(yaw*180/Math.PI).toFixed(1);toast('初始位姿已填写，请核对后点击设置粗定位');
  },
  async initial(){
    const {identity}=await this.current(),fields=['initialPoseX','initialPoseY','initialPoseYaw'].map(id=>this.byId(id).value.trim());
    if(fields.some(x=>x==='') || fields.some(x=>!Number.isFinite(Number(x))))throw new Error('请填写有限的 X、Y 和朝向');
    const [x,y,degrees]=fields.map(Number);if(degrees < -180 || degrees > 180)throw new Error('朝向需在 -180 至 180 度');
    await this.submit('/api/v1/localization/initial-pose',{...identity,pose:{x_m:x,y_m:y,yaw_rad:degrees*Math.PI/180},std:{x_m:.25,y_m:.25,yaw_rad:.2}});
  },
  async simpleLocalization(path,extra={}){const {identity}=await this.current();return api(path,{...identity,...extra,request_id:this.requestId()},{timeoutMs:2500});},
  async global(){
    const {identity}=await this.current();
    if(!window.confirm('将重新搜索小车的地图位置，之前的定位确认会失效。继续吗？'))return;
    await this.submit('/api/v1/localization/global',identity);
  },
  async confirm(){
    if(!window.confirm('已在实车和地图上核对位置、车头方向及雷达贴合？确认后才允许地图导航。'))return;
    await this.simpleLocalization('/api/v1/localization/confirm',{observed:true});toast('已记录实车位姿核对');
  },
  chooseGoal(pose){
    const map=this.mapIdentity();const active=window.TulayNavigation?.liveValue?.gateway;
    if(active?.active_map?.map_id!==map.map_id || active?.active_map?.map_revision!==map.map_revision || !active.readiness?.map_loaded)
      throw new Error('请先加载并定位这张地图');
    this.goal={...pose,...map};this.path=null;
    this.byId('h7GoalLabel').textContent='地图目标：X '+pose.x_m.toFixed(2)+' / Y '+pose.y_m.toFixed(2)+' m，朝向 '+(pose.yaw_rad*180/Math.PI).toFixed(0)+'°';
    this.update(active);window.TulayDriveMap?.draw();toast('已选择地图目标，尚未运动');
  },
  async preview(){
    if(!this.goal)throw new Error('请先在地图选择目标');const {identity}=await this.current();
    if(identity.map_id!==this.goal.map_id || identity.map_revision!==this.goal.map_revision)throw new Error('地图已切换，请重新选点');
    await this.submit('/api/v1/navigation/preview',{...identity,pose:{x_m:this.goal.x_m,y_m:this.goal.y_m,yaw_rad:this.goal.yaw_rad}});
  },
  limits(){
    const a=this.byId('navGoalTimeout').value.trim(),b=this.byId('navProgressTimeout').value.trim(),total=Number(a),progress=Number(b);
    if(!a || !Number.isFinite(total) || total<30 || total>3600)throw new Error('单点最长时间需为 30 至 3600 秒');
    if(!b || !Number.isFinite(progress) || progress<10 || progress>600)throw new Error('无进展时间需为 10 至 600 秒');
    return {goal_timeout_s:total,no_progress_timeout_s:progress};
  },
  async execute(){
    if(!this.goal)throw new Error('请先在地图选择目标');const {identity,state}=await this.current();
    if(identity.map_id!==this.goal.map_id || identity.map_revision!==this.goal.map_revision)throw new Error('地图已切换，请重新选点');
    if(!state.readiness?.can_send_goal)throw new Error(state.readiness?.reasons?.join('；') || '导航未就绪');
    const seconds=Number(this.byId('pointSupervisionSeconds').value);
    await this.submit('/api/v1/navigation/goals',{...identity,pose:{x_m:this.goal.x_m,y_m:this.goal.y_m,yaw_rad:this.goal.yaw_rad},
      control_epoch:state.control_epoch,supervision_timeout_s:Math.max(1,Math.min(30,Number.isFinite(seconds)?seconds:5)),...this.limits()},true);
  },
  async executeTask(map,taskId){
    const {identity,state}=await this.current(map);
    if(!state.readiness?.can_send_goal)throw new Error(state.readiness?.reasons?.join('；') || '导航未就绪');
    const seconds=Number(this.byId('pointSupervisionSeconds').value);
    await this.submit('/api/v1/navigation/tasks',{...identity,task_id:taskId,control_epoch:state.control_epoch,
      supervision_timeout_s:Math.max(1,Math.min(30,Number.isFinite(seconds)?seconds:5)),...this.limits()},true);
  },
  async cancel(){
    const id=this.activeJob || window.TulayNavigation?.liveValue?.gateway?.active_job;
    if(id)await api('/api/v1/navigation/goals/'+id+'/cancel',{}, {timeoutMs:2500});
    else await api('/api/control/stop',{}, {timeoutMs:2500});
    toast('已请求取消并停车');
  },
  onHidden(){
    if(!this.activeJob)return;
    const url='/api/v1/navigation/goals/'+this.activeJob+'/cancel';
    try{fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({csrf}),keepalive:true});}catch(_){}
    clearInterval(this.heartbeatTimer);this.heartbeatTimer=null;
  },
  renderOverlay(ctx,project){
    const map=window.TulayNavigation?.savedMap;if(!map || this.identityKey!==map.id+':'+map.revision)return;
    ctx.save();
    const particles=window.TulayNavigation?.liveValue?.gateway?.localization?.particles || [];
    ctx.fillStyle='#6b75d5';ctx.globalAlpha=.42;
    for(const [x,y,yaw] of particles){const [px,py]=project(x,y);ctx.save();ctx.translate(px,py);ctx.rotate(-yaw);ctx.beginPath();ctx.moveTo(5,0);ctx.lineTo(-3,-2);ctx.lineTo(-3,2);ctx.closePath();ctx.fill();ctx.restore();}
    ctx.globalAlpha=1;
    if(this.path?.length){ctx.strokeStyle='#a773dc';ctx.lineWidth=3;ctx.setLineDash([6,4]);ctx.beginPath();
      this.path.forEach(([x,y],i)=>{const q=project(x,y);i?ctx.lineTo(...q):ctx.moveTo(...q);});ctx.stroke();ctx.setLineDash([]);}
    if(this.goal){const [x,y]=project(this.goal.x_m,this.goal.y_m),a=this.goal.yaw_rad;ctx.strokeStyle='#dc8c2d';ctx.fillStyle='#dc8c2d';ctx.lineWidth=2;
      ctx.beginPath();ctx.arc(x,y,9,0,Math.PI*2);ctx.stroke();ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+28*Math.cos(a),y-28*Math.sin(a));ctx.stroke();}
    ctx.restore();
  },
  setup(){
    const bind=(id,fn)=>this.byId(id).addEventListener('click',()=>this.attempt(fn));
    bind('prepareNavInputs',()=>this.submit('/api/v1/inputs/start',{}));
    bind('startMapping',()=>this.mapping(false));bind('restartMapping',()=>this.mapping(true));
    bind('stopMapping',()=>this.submit('/api/v1/mapping/stop',{}));bind('loadLocalization',()=>this.load());bind('startNav2',()=>this.navStart());
    bind('pickInitialPose',()=>this.pickInitial());bind('sendInitialPose',()=>this.initial());bind('globalLocalization',()=>this.global());
    bind('nomotionUpdate',async()=>{await this.simpleLocalization('/api/v1/localization/nomotion-update');toast('已请求静止更新');});
    bind('confirmLocalization',()=>this.confirm());bind('previewNavGoal',()=>this.preview());bind('executeNavGoal',()=>this.execute());bind('cancelNavGoal',()=>this.cancel());
    document.addEventListener('visibilitychange',()=>{if(document.hidden)this.onHidden();});window.addEventListener('pagehide',()=>this.onHidden());
    this.update(null);
  }
};
window.TulayH7.setup();
