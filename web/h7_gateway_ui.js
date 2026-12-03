'use strict';
// Map-frame navigation is separate from the legacy encoder-odometry jog.
window.TulayH7={
  goal:null,path:null,pickingInitial:false,initialDraft:null,activeJob:null,heartbeatTimer:null,watchToken:0,identityKey:'',gateway:null,jobView:null,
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
  confirmationReasons(state){
    const r=state?.readiness,loc=state?.localization,reasons=[];
    if(!state?.available)return ['定位后台未连接'];
    if(!r?.map_loaded)return ['请先加载当前地图并开启 AMCL'];
    if(!r.inputs_ready)reasons.push('雷达扫描、里程计或 TF 尚未就绪');
    if(!loc?.initialized)reasons.push('尚未收到初始化后的 AMCL 位姿，请先设置粗定位或全局重定位');
    else{
      if(!loc.covariance_ok)reasons.push('定位粒子尚未收敛');
      if(!loc.operator_confirmed && !loc.stable)reasons.push('请停车并等待初次定位稳定');
      if(!loc.scan_alignment?.passes)reasons.push('雷达扫描尚未与地图贴合'+(Number.isFinite(loc.scan_alignment?.ratio)?'（当前 '+Math.round(loc.scan_alignment.ratio*100)+'%）':''));
    }
    if(state.active_job || state.operation_job)reasons.push('请等待当前任务结束');
    return reasons;
  },
  updateLocalization(state){
    const loc=state?.localization,r=state?.readiness,issues=this.confirmationReasons(state);
    const method=loc?.method==='global'?'全局重定位':loc?.method==='initial_pose'?'粗定位':'未选择初始化方式';
    const label=!state?.available?'等待定位后台':loc?.operator_confirmed?(r?.localization_converged?'定位已确认 · 可连续导航':'定位确认已保留 · 等待实时数据'):!r?.map_loaded?'第 1 步：加载地图并定位':!loc?.initialized?'第 2 步：选择粗定位或全局重定位':!loc?.covariance_ok || !loc.stable || !loc.scan_alignment?.passes?'第 3 步：等待初次扫描匹配并停稳':'第 4 步：核对后确认实车位姿';
    this.byId('localizationStatusText').textContent=label;
    this.byId('localizationStatusDetail').textContent=loc?.operator_confirmed?'本地图定位确认已保留，无需每次导航重新定位。'+(issues.length?issues.join('；')+'。':'')+'位置不正确时，可手动设置粗定位或全局重定位。':issues.length?issues.join('；'):method+' · 扫描贴合 '+Math.round((loc?.scan_alignment?.ratio || 0)*100)+'% · 请核对地图中的实际位置及车头方向';
    const busy=Boolean(state?.active_job || state?.operation_job);
    for(const id of ['pickInitialPose','sendInitialPose','globalLocalization'])this.byId(id).disabled=busy || !r?.map_loaded;
    this.byId('loadLocalization').disabled=busy;
    this.byId('nomotionUpdate').disabled=busy || !r?.map_loaded || !loc?.initialized;
    this.byId('confirmLocalization').disabled=Boolean(loc?.operator_confirmed) || issues.length>0;
    this.byId('confirmLocalization').textContent=loc?.operator_confirmed?'本地图位姿已确认':'3. 核对并确认实车位姿';
    this.byId('confirmLocalization').title=issues.join('；');
    const start=this.byId('startNav2');
    const ready=r?.navigation_nodes_active===true;
    const starting=state?.mode==='STARTING_NAVIGATION' || Boolean(this.navStartPending);
    start.disabled=starting || ready || busy || !loc?.operator_confirmed || !r?.localization_converged;
    start.textContent=starting?'正在启动导航':ready?'导航已启动':'启动导航';
  },
  async refreshLocalization(){
    const state=await api('/api/v1/navigation/readiness');
    const n=window.TulayNavigation;
    if(n?.liveValue)n.liveValue.gateway=state;
    if(n?.value)n.value.gateway=state;
    this.update(state);n?.draw();
    return state;
  },
  update(gateway){
    this.gateway=gateway;
    this.gatewayReceivedAt=performance.now();
    const active=gateway?.active_map,key=active?active.map_id+':'+active.map_revision:'';
    if(key!==this.identityKey){this.identityKey=key;this.path=null;this.pickingInitial=false;this.initialDraft=null;}
    const manager=window.TulayMapManager,point=manager?.points.find(p=>p.id===manager.steps[manager.selectedStep]);
    if(point && manager.mapOnDrive() && (point.yaw===null || Number.isFinite(point.yaw)))this.goal={x_m:point.x,y_m:point.y,yaw_rad:point.yaw,...this.mapIdentity(manager.map)};
    else if(!manager?.steps.length)this.goal=null;
    const r=gateway?.readiness,job=this.jobView;
    const loc=gateway?.localization;
    let label=!gateway?.available?'未连接':loc?.operator_confirmed?(!r?.localization_converged?'定位已确认 · 等待实时数据':!r.navigation_nodes_active?'待启动导航':r.can_send_goal?'导航就绪':'定位已确认'):!r?.inputs_ready?'等待传感器':!r?.map_loaded?'待加载地图':!r?.localization_initialized?'待设置初始位姿':!loc?.covariance_ok || !loc?.scan_alignment?.passes?(loc?.method==='global'?'全局重定位搜索中':'定位匹配中'):!loc.stable?'等待初次定位稳定':'待人工核对确认';
    if(gateway?.active_job || this.activeJob)label=job?.state==='CANCELING'?'正在取消':'导航执行中';
    else if(gateway?.operation_job)label='正在处理';
    this.byId('h7NavStatus').textContent=label;
    const reasons=r?.reasons || ['ROS 网关未连接'];
    this.byId('h7NavReasons').textContent=reasons.length?reasons.map(reason=>'• '+reason).join('\n'):'当前地图导航已就绪';
    this.byId('h7NavStatus').title=reasons.join('；');
    this.updateLocalization(gateway);
    this.byId('previewNavGoal').disabled=!this.goal || !r?.localization_converged || !r?.navigation_nodes_active || Boolean(this.activeJob || gateway?.operation_job);
    this.byId('cancelNavGoal').disabled=!this.activeJob && !gateway?.active_job;
    const busy=Boolean(gateway?.operation_job || gateway?.active_job || this.activeJob);
    this.byId('mappingResultHint').textContent=this.mappingCaptureError || (manager?.pendingCapture?'本次建图结果已保留，停止后可命名保存。':'停止建图会先保留本次结果，之后仍可保存。');
    const running=Boolean(gateway?.managed_processes?.mapping);
    this.byId('stopMapping').disabled=!running || busy;this.byId('startMapping').disabled=!gateway?.available || running || busy;
    this.byId('navigationEngineStatus').textContent=gateway?.mode==='STARTING_NAVIGATION' || this.navStartPending
      ? '正在检查输入并启动 Nav2…'
      : r?.can_send_goal?'导航就绪':r?.navigation_nodes_active?'导航服务已启动'
      : loc?.operator_confirmed?'导航未启动，可手动重试':'确认定位后自动启动';
    const stopInputs=this.byId('stopNavInputs');
    if(stopInputs)stopInputs.disabled=Boolean(gateway?.active_job || gateway?.operation_job || ['mapping','localization','navigation'].some(n=>gateway?.managed_processes?.[n]));
    manager?.refreshControls();
  },
  async submit(path,data,motion=false){
    const result=await api(path,{...data,request_id:data.request_id || this.requestId()},{timeoutMs:2500});
    if(result.state==='REJECTED' || result.state==='FAILED')throw new Error(result.reason || '请求被拒绝');
    if(result.mapping_capture){
      this.mappingCaptureError=null;
      window.TulayMapManager.pendingCapture=result.mapping_capture;
      this.mappingCaptureJobs ||= {};if(result.job_id)this.mappingCaptureJobs[result.job_id]=result.mapping_capture;
    }
    if(result.job_id){
      if(motion)this.startMonitoring(result.job_id);
      else this.watch(result.job_id,false,++this.watchToken);
      toast('已提交任务，等待 ROS 处理');
    }
    if(result.capture_warning){this.mappingCaptureError='本次地图结果未保留：'+result.capture_warning;window.TulayMapManager.pendingCapture=null;toast(this.mappingCaptureError);}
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
        const data=await api('/api/v1/jobs/'+id,null,{timeoutMs:1800}),job={...data,job_id:data.job_id || id};
        this.jobView=job;
        const states={PENDING:'等待受理',RUNNING:'正在处理',GOAL_PENDING:'等待导航接受',EXECUTING:'导航中',ARRIVED:'已到达',SETTLING:'到点停车中',WAITING_TIME:'定时停留',WAITING_OPERATOR:'等待人工继续',CONTINUING:'已人工放行',CANCELING:'正在取消',SUCCEEDED:'已完成',CANCELED:'已取消',ABORTED:'已中止',FAILED:'失败',REJECTED:'未受理'};
        this.byId('navigationTaskStatus').textContent=(states[job.state] || job.state)+(job.point_index?' · 第 '+job.point_index+(job.point_count?'/'+job.point_count:'')+' 点':'')+(job.lap?' · 第 '+job.lap+' 圈':'')+(job.feedback?.distance_remaining_m!==undefined?' · 剩余 '+job.feedback.distance_remaining_m.toFixed(2)+' m':'')+(job.reason?' · '+job.reason:'');
        if(job.state==='WAITING_TIME')this.byId('navigationTaskStatus').textContent+=' · 剩余 '+Math.ceil(job.wait_remaining_s || 0)+' 秒';
        const canContinue=motion && this.activeJob===id && job.state==='WAITING_OPERATOR' && Boolean(job.wait_token);
        this.byId('continueTask').disabled=!canContinue;this.byId('continueTask').classList.toggle('hidden',!canContinue);
        window.TulayTaskLog?.onJob(job);
        if(['SUCCEEDED','CANCELED','ABORTED','FAILED','REJECTED'].includes(job.state)){
          if(motion && this.activeJob===id){clearInterval(this.heartbeatTimer);this.activeJob=null;}
          if(job.state==='SUCCEEDED' && job.kind==='preview' && job.result){
            const map=window.TulayNavigation?.savedMap;
            if(map?.id===job.result.map_id && map?.revision===job.result.map_revision){this.path=job.result.points;window.TulayDriveMap?.draw();}
          }
          if(job.state==='SUCCEEDED' && job.kind==='mapping_stop' && this.mappingCaptureJobs?.[id]){
            window.TulayMapManager.pendingCapture=this.mappingCaptureJobs[id];delete this.mappingCaptureJobs[id];
            await window.TulayMapManager.openSaveDialog('capture');
          }
          toast(job.reason || (job.state==='SUCCEEDED'?'任务已完成':'任务结束：'+job.state));return job;
        }
      }catch(_){this.byId('navigationTaskStatus').textContent='任务连接延迟，等待更新';}
      await new Promise(resolve=>setTimeout(resolve,500));
    }
  },
  async continueTask(){
    const job=this.jobView;
    if(!job || this.activeJob!==job.job_id || job.state!=='WAITING_OPERATOR' || !job.wait_token)throw new Error('当前页面没有可放行的等待步骤');
    this.byId('continueTask').disabled=true;
    const result=await api('/api/v1/navigation/tasks/'+job.job_id+'/continue',{wait_token:job.wait_token},{timeoutMs:1800});
    toast(result.duplicate?'该步骤已放行':'已放行当前点，继续任务');
  },
  async mapping(reset){
    if(reset && !window.confirm('重新建图会结束当前由网页启动的 SLAM，请先保存需要保留的地图。继续吗？'))return;
    if(!window.TulayNavigation.showLiveMap())return;
    window.TulayMapManager.applyDriveSource();await this.submit('/api/v1/mapping/start',{reset});
  },
  async load(){
    const identity=this.mapIdentity(),state=await api('/api/v1/navigation/readiness');
    if(state.active_map?.map_id===identity.map_id && state.active_map?.map_revision===identity.map_revision && state.readiness?.map_loaded){
      this.update(state);
      if(state.localization?.operator_confirmed && state.readiness.localization_converged)
        await this.navStart({identity,state});
      else toast('当前地图定位会话已加载，请核对并确认位姿');
      return;
    }
    this.goal=null;this.path=null;this.initialDraft=null;
    await this.submit('/api/v1/localization/start',identity);
  },
  async navStart(prepared){
    if(this.navStartPending)return;
    this.navStartPending=true;
    this.byId('startNav2').disabled=true;
    this.byId('navigationEngineStatus').textContent='正在检查输入并启动 Nav2…';
    try{
      const {identity,state}=prepared || await this.current();
      const selected=this.mapIdentity();
      if(selected.map_id!==identity.map_id || selected.map_revision!==identity.map_revision)
        throw new Error('地图已切换，请在当前地图确认定位');
      if(state.readiness?.navigation_nodes_active){toast('导航已就绪，可选择任务执行');return;}
      if(state.mode==='STARTING_NAVIGATION')return;
      if(state.active_job || state.operation_job)throw new Error('请等待当前操作结束后再启动导航');
      if(!state.localization?.operator_confirmed || !state.readiness?.localization_converged)
        throw new Error('请等待定位数据就绪后再启动导航');
      await this.submit('/api/v1/navigation/start',identity);
    }finally{
      this.navStartPending=false;
      if(this.gateway)this.updateLocalization(this.gateway);
    }
  },
  async pickInitial(){
    await this.current();window.TulayMapManager?.setPicking(false);window.TulayDriveMap?.cancelManualPointSelection?.();
    if(window.TulayNavigation)window.TulayNavigation.pickingAlignment=false;
    this.pickingInitial=true;this.byId('localizationTools').open=false;
    toast('点击地图选择位置后填写朝向，或从实车位置拖向车头方向；完成后点击“设置粗定位”');
  },
  setInitial(start,yaw){
    this.initialDraft={x_m:start.x,y_m:start.y,yaw_rad:yaw,...this.mapIdentity()};
    this.pickingInitial=false;this.byId('initialPoseX').value=start.x.toFixed(3);this.byId('initialPoseY').value=start.y.toFixed(3);
    this.byId('initialPoseYaw').value=(yaw*180/Math.PI).toFixed(1);this.byId('localizationTools').open=true;
    window.TulayDriveMap?.draw();toast('初始位姿已填写，尚未提交给 AMCL；核对朝向后点击“设置粗定位”');
  },
  async initial(){
    const {identity,state}=await this.current(),fields=['initialPoseX','initialPoseY','initialPoseYaw'].map(id=>this.byId(id).value.trim());
    if(fields.some(x=>x==='') || fields.some(x=>!Number.isFinite(Number(x))))throw new Error('请填写有限的 X、Y 和朝向');
    const [x,y,degrees]=fields.map(Number);if(degrees < -180 || degrees > 180)throw new Error('朝向需在 -180 至 180 度');
    if(state.localization?.initialized && !window.confirm('重新设置粗定位会替换当前定位结果，并清除实车位姿确认。继续吗？'))return;
    this.initialDraft=null;this.pickingInitial=false;
    await this.submit('/api/v1/localization/initial-pose',{...identity,pose:{x_m:x,y_m:y,yaw_rad:degrees*Math.PI/180},std:{x_m:.25,y_m:.25,yaw_rad:.2}});
  },
  async simpleLocalization(path,extra={}){const {identity}=await this.current();return api(path,{...identity,...extra,request_id:this.requestId()},{timeoutMs:2500});},
  async global(){
    const {identity}=await this.current();
    if(!window.confirm('全局重定位将放弃当前粗定位或已匹配结果，在整张地图重新搜索，并清除实车位姿确认。无需与粗定位依次点击。继续吗？'))return;
    this.initialDraft=null;this.pickingInitial=false;
    await this.submit('/api/v1/localization/global',identity);
  },
  async confirm(){
    const {identity,state}=await this.current(),reasons=this.confirmationReasons(state);
    if(reasons.length)throw new Error('暂不能确认实车位姿：'+reasons.join('；'));
    if(!window.confirm('已在实车和地图上核对位置、车头方向及雷达贴合？确认后才允许地图导航。'))return;
    await api('/api/v1/localization/confirm',{...identity,observed:true,request_id:this.requestId()});
    try{
      const state=await this.refreshLocalization();
      await this.navStart({identity,state});
    }catch(error){
      toast('位姿已确认，自动启动未完成：'+error.message+'。可用「启动导航」重试。');
    }
  },
  chooseGoal(pose){
    const map=this.mapIdentity();this.goal={...pose,...map};this.path=null;
    this.byId('h7GoalLabel').textContent='当前点：X '+pose.x_m.toFixed(2)+' / Y '+pose.y_m.toFixed(2)+' m，'+(pose.yaw_rad===null?'不指定朝向':(pose.yaw_rad*180/Math.PI).toFixed(0)+'°');
    this.update(this.gateway || window.TulayNavigation?.liveValue?.gateway);window.TulayDriveMap?.draw();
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
  showPreparation(reason){
    window.TulayConsole?.show('drive');this.byId('localizationTools').open=true;
    this.byId('navigationTaskStatus').textContent=reason || '请先加载地图并确认位姿，确认后会自动启动 Nav2。';
    this.byId('driveMapWorkspace').scrollIntoView?.({block:'start',behavior:'smooth'});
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
    const map=window.TulayNavigation?.savedMap;if(!map)return;
    window.TulayMapManager?.renderDrive(ctx,project);
    if(this.identityKey!==map.id+':'+map.revision)return;
    ctx.save();
    const draft=this.initialDraft;
    if(draft?.map_id===map.id && draft.map_revision===map.revision){
      const [x,y]=project(draft.x_m,draft.y_m);ctx.strokeStyle='#845ac7';ctx.fillStyle='#845ac7';ctx.lineWidth=2;ctx.setLineDash([5,4]);
      ctx.beginPath();ctx.arc(x,y,12,0,Math.PI*2);ctx.moveTo(x,y);ctx.lineTo(x+35*Math.cos(draft.yaw_rad),y-35*Math.sin(draft.yaw_rad));ctx.stroke();ctx.setLineDash([]);
      ctx.font='12px sans-serif';ctx.fillText('待提交粗定位',x+14,y-14);
    }
    const particles=window.TulayNavigation?.liveValue?.gateway?.localization?.particles || [];
    ctx.fillStyle='#6b75d5';ctx.globalAlpha=.42;
    for(const [x,y,yaw] of particles){const [px,py]=project(x,y);ctx.save();ctx.translate(px,py);ctx.rotate(-yaw);ctx.beginPath();ctx.moveTo(5,0);ctx.lineTo(-3,-2);ctx.lineTo(-3,2);ctx.closePath();ctx.fill();ctx.restore();}
    ctx.globalAlpha=1;
    if(this.path?.length){ctx.strokeStyle='#a773dc';ctx.lineWidth=3;ctx.setLineDash([6,4]);ctx.beginPath();
      this.path.forEach(([x,y],i)=>{const q=project(x,y);i?ctx.lineTo(...q):ctx.moveTo(...q);});ctx.stroke();ctx.setLineDash([]);}
    if(this.goal && !window.TulayMapManager?.steps.length){const [x,y]=project(this.goal.x_m,this.goal.y_m),a=this.goal.yaw_rad;ctx.strokeStyle='#dc8c2d';ctx.fillStyle='#dc8c2d';ctx.lineWidth=2;
      ctx.beginPath();ctx.arc(x,y,9,0,Math.PI*2);ctx.stroke();if(Number.isFinite(a)){ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+28*Math.cos(a),y-28*Math.sin(a));ctx.stroke();}}
    ctx.restore();
  },
  setup(){
    const bind=(id,fn)=>this.byId(id).addEventListener('click',()=>this.attempt(fn));
    bind('prepareNavInputs',()=>this.submit('/api/v1/inputs/start',{}));
    bind('stopNavModes',()=>this.submit('/api/v1/platform/idle',{}));
    bind('stopNavInputs',()=>this.submit('/api/v1/inputs/stop',{}));
    bind('startMapping',()=>this.mapping(false));bind('restartMapping',()=>this.mapping(true));
    bind('stopMapping',()=>this.submit('/api/v1/mapping/stop',{}));bind('loadLocalization',()=>this.load());bind('startNav2',()=>this.navStart());
    bind('pickInitialPose',()=>this.pickInitial());bind('sendInitialPose',()=>this.initial());bind('globalLocalization',()=>this.global());
    bind('nomotionUpdate',async()=>{await this.simpleLocalization('/api/v1/localization/nomotion-update');toast('已请求静止更新');});
    bind('confirmLocalization',()=>this.confirm());bind('previewNavGoal',()=>this.preview());bind('executeNavGoal',()=>window.TulayMapManager.executeCurrent());bind('cancelNavGoal',()=>this.cancel());
    bind('openNavigationPreparation',()=>this.showPreparation());
    bind('continueTask',()=>this.continueTask());
    document.addEventListener('visibilitychange',()=>{if(document.hidden)this.onHidden();});window.addEventListener('pagehide',()=>this.onHidden());
    const menus=[...document.querySelectorAll('.map-tool-menu')];
    function fitMenu(menu) {
      const panel = menu.querySelector('.map-tool-popover');
      const trigger = menu.querySelector('summary').getBoundingClientRect();
      const viewport = document.documentElement;
      const margin = 8;
      const ceiling = Math.ceil(document.querySelector('.app > header').getBoundingClientRect().bottom) + margin;
      const floor = viewport.clientHeight - margin;
      const compact = viewport.clientWidth <= 900 || viewport.clientHeight <= 520;
      const below = Math.max(trigger.bottom + margin, ceiling);
      const top = compact || floor - below < 160 ? ceiling : below;
      const anchor = menu.classList.contains('nav-status-menu') ? trigger.right - panel.offsetWidth : trigger.left;
      panel.style.left = Math.max(margin, Math.min(anchor, viewport.clientWidth - panel.offsetWidth - margin)) + 'px';
      panel.style.top = Math.round(top) + 'px';
      panel.style.maxHeight = Math.max(1, floor - top) + 'px';
    }
    function closeMenu(menu) {
      menu.open = false;
      menu.querySelector('summary').focus({preventScroll:true});
    }
    for (const menu of menus) {
      menu.querySelector('.map-menu-close').addEventListener('click', () => closeMenu(menu));
      menu.addEventListener('keydown', event => {
        if (event.key === 'Escape' && menu.open) {
          event.preventDefault();
          closeMenu(menu);
        }
      });
      menu.addEventListener('toggle', () => {
        if (!menu.open) return;
        for (const other of menus) if (other !== menu) other.open = false;
        fitMenu(menu);
      });
    }
    function refitOpenMenu() {
      const open = menus.find(menu => menu.open);
      if (open) fitMenu(open);
    }
    window.addEventListener('resize', refitOpenMenu);
    window.addEventListener('scroll', refitOpenMenu, {passive:true});
    document.addEventListener('pointerdown',event=>{for(const menu of menus)if(menu.open && !menu.contains(event.target))menu.open=false;});
    this.update(null);
  }
};
window.TulayH7.setup();
