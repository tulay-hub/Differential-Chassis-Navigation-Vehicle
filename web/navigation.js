'use strict';
// Read-only ROS layers rendered on the existing wheel-odometry driving canvas.
window.TulayNavigation={
  active:false,busy:false,timer:null,epoch:0,request:null,value:null,image:null,version:null,
  mode:'cloud',frameMode:'odom',savedMap:null,liveValue:null,cloud:null,cloudBusy:false,mapAnchor:null,encoderOnly:false,
  pickingAlignment:false,manualAlignment:null,lastDisplayAlignment:null,
  byId(id){return document.getElementById(id);},
  setup(){
    this.checkViews=new WeakMap();
    this.byId('navFitMap').addEventListener('click',()=>this.fit());
    this.byId('navShowRobot').addEventListener('change',()=>this.draw());
    this.byId('navShowScan').addEventListener('change',()=>{
      if(this.active && this.wantsCloud())this.pollCloud();
      else{clearTimeout(this.cloudTimer);this.cloudRequest?.abort();}
      this.draw();
    });
    this.byId('encoderView')?.addEventListener('click',()=>this.showEncoderView());
    for(const id of ['alignDisplay','alignDisplayMenu'])this.byId(id)?.addEventListener('click',()=>this.startDisplayAlignment());
    this.byId('clearDisplayAlignment')?.addEventListener('click',()=>this.clearDisplayAlignment());
    this.byId('viewCurrentMapping')?.addEventListener('click',()=>this.showLiveMap());
    this.byId('applyDisplayAlignment')?.addEventListener('click',()=>{
      const values=['initialPoseX','initialPoseY','initialPoseYaw'].map(id=>this.byId(id).value.trim()),numbers=values.map(Number);
      if(values.some(v=>v==='') || !numbers.every(Number.isFinite) || Math.abs(numbers[2])>180){this.notify('请填写车辆在此地图中的 X、Y 和 -180 至 180 度朝向');return;}
      if(this.startDisplayAlignment())this.setDisplayAlignment({x:numbers[0],y:numbers[1]},numbers[2]*Math.PI/180);
    });
    document.addEventListener('visibilitychange',()=>{if(document.hidden)this.deactivate();else if(window.TulayConsole.view==='drive')this.activate();});
    setTimeout(()=>{if(typeof authenticated!=='undefined' && authenticated && window.TulayConsole.view==='drive')this.activate();},0);
  },
  wantsCloud(){return this.mode==='cloud' && this.byId('navShowScan').checked!==false;},
  pollDelay(){return window.TulayDriveMap?.motionActive?.()?300:200;},
  activate(){if(this.active)return;this.active=true;this.resize();this.poll();if(this.wantsCloud())this.pollCloud();},
  deactivate(){this.active=false;this.epoch++;clearTimeout(this.timer);clearTimeout(this.expireTimer);this.expireTimer=null;clearTimeout(this.cloudTimer);this.request?.abort();this.cloudRequest?.abort();},
  resize(){window.TulayDriveMap?.resize();},
  resetFrame(){this.mapAnchor=null;this.lastDisplayAlignment=null;this.manualAlignment=null;this.pickingAlignment=false;if(this.cloud)this.cloud.anchor=null;},
  savedKey(){return this.savedMap?this.savedMap.id+':'+this.savedMap.revision:'';},
  displayKey(){return this.savedKey() || 'live:'+(this.liveValue?.map?.source_reference || this.liveValue?.map?.version || '');},
  notify(text){if(typeof toast==='function')toast(text);},
  startDisplayAlignment(){
    const view=window.TulayDriveMap?.view();
    if(!this.savedMap || !this.image || !view?.fresh){this.notify('请先打开保存地图，并等待新鲜编码器数据');return false;}
    if(window.TulayDriveMap?.motionActive?.()){this.notify('请先停车，再对齐显示位置');return false;}
    if(window.TulayH7?.activeJob || this.liveValue?.gateway?.active_job || this.liveValue?.gateway?.operation_job){this.notify('请先结束当前任务再调整显示');return false;}
    this.pickingAlignment=true;if(window.TulayH7)window.TulayH7.pickingInitial=false;
    window.TulayDriveMap?.cancelManualPointSelection?.();
    window.TulayMapManager?.setPicking?.(false);this.byId('mapViewTools').open=false;
    this.byId('map').classList.add('display-align');this.notify('在地图上的小车实际位置按住，向车头方向拖动；仅调整显示');this.draw();return true;
  },
  setDisplayAlignment(position,yaw){
    const view=window.TulayDriveMap?.view(),wheel=view?.poseAt(performance.now());
    if(!this.pickingAlignment || !this.savedMap || !view?.fresh || !wheel || ![position?.x,position?.y,yaw].every(Number.isFinite)){
      this.notify('缺少有效位置或新鲜编码器数据，请重新对齐');return false;
    }
    this.manualAlignment={key:this.savedKey(),process:view.process,frame:this.align({x_m:position.x,y_m:position.y,yaw_rad:yaw},wheel)};
    this.byId('initialPoseX').value=position.x.toFixed(3);this.byId('initialPoseY').value=position.y.toFixed(3);this.byId('initialPoseYaw').value=(yaw*180/Math.PI).toFixed(1);
    this.pickingAlignment=false;this.lastDisplayAlignment=null;this.byId('map').classList.remove('display-align');
    this.byId('navShowRobot').checked=true;this.setMode('cloud');this.notify('已手动对齐显示；正式导航仍需地图定位');return true;
  },
  clearDisplayAlignment(){
    this.manualAlignment=null;this.lastDisplayAlignment=null;this.pickingAlignment=false;this.byId('map').classList.remove('display-align');this.draw();
  },
  selectSaved(map){
    const changed=(this.savedMap?.id || null)!==(map?.id || null) || this.savedMap?.revision!==map?.revision;
    if(map && changed && window.TulayMapManager?.canChangeMap?.(map)===false)return false;
    const frame=map || this.liveValue?.map?'map':'odom';
    const frameChanged=frame!==this.frameMode;
    if((changed || frameChanged) && window.TulayDriveMap?.changeFrame(frame==='map')===false)return false;
    if(changed || frameChanged)this.resetFrame();
    if(map && !this.savedMap)this.liveMode=this.mode;
    this.savedMap=map;this.frameMode=frame;this.encoderOnly=false;this.lastPose=null;this.fitPending=changed || frameChanged;
    this.byId('returnLiveMap').classList.toggle('hidden',!map);
    this.byId('navCursor').textContent=frame==='map'?'地图坐标 · 点击查看位置':'里程计坐标';
    this.setMode(map?'cloud':this.liveMode || 'cloud');
    const live=this.liveValue || {map:null,pose:null,scan:null,checks:[],reasons:[],data_ready:false};
    this.value=this.forDisplay(live);this.paint(this.value);this.loadMap(this.value.map);
    window.TulayMapManager?.attachDriveMap?.(map);window.TulayDriveMap?.refresh();this.draw();return true;
  },
  showEncoderView(){
    if(window.TulayDriveMap?.changeFrame(false)===false)return false;
    this.resetFrame();this.savedMap=null;this.frameMode='odom';this.encoderOnly=true;this.mode='grid';
    this.byId('mapRenderMode').value='grid';this.byId('returnLiveMap').classList.remove('hidden');
    this.value=this.forDisplay(this.liveValue || {map:null,pose:null,scan:null,checks:[],reasons:[],data_ready:false});
    window.TulayMapManager?.refreshControls();window.TulayDriveMap?.refresh();this.draw();return true;
  },
  showLiveMap(){
    if(this.savedMap && !this.selectSaved(null))return false;
    if(this.frameMode!=='map' && window.TulayDriveMap?.changeFrame(true)===false)return false;
    this.frameMode='map';this.encoderOnly=false;this.fitPending=true;this.byId('returnLiveMap').classList.remove('hidden');this.setMode('cloud');this.byId('navCursor').textContent='实时地图 · map 坐标';
    this.value=this.forDisplay(this.liveValue || {map:null,pose:null,scan:null,checks:[],reasons:[],data_ready:false});
    this.loadMap(this.value.map);window.TulayDriveMap?.refresh();this.draw();if(this.image && this.imageMap && !this.imageMap.id){this.fitPending=false;this.fit();}return true;
  },
  savedMatches(value){
    const active=value?.gateway?.active_map;
    if(active)return Boolean(this.savedMap && active.map_id===this.savedMap.id && active.map_revision===this.savedMap.revision && value?.gateway?.readiness?.map_loaded);
    const saved=this.savedMap?.source_reference,current=value?.map?.source_reference;
    if(saved && current)return saved===current && this.savedMap.frame_id===value.map.frame_id;
    return Boolean(this.savedMap?.source_version && value?.map?.version===this.savedMap.source_version);
  },
  trailMapKey(){
    if(this.savedMap)return this.savedKey();
    const ref=this.liveValue?.map?.source_reference;
    return ref?'live:'+ref:'';
  },
  recordMapTrail(){
    // Only the map pose matters for drawing. Scan and control readiness
    // still gate navigation, not the history of a valid measured position.
    const pose=this.value?.pose;
    const key=this.trailMapKey();
    if(!key || this.frameMode!=='map' || this.transportDelayed || !this.value?.map ||
       pose?.frame_id!=='map' || ![pose.x_m,pose.y_m,pose.age_s].every(Number.isFinite))return;
    if(this.savedMap && !this.savedMatches(this.liveValue))return;
    const sampledAt=this.receivedAt-pose.age_s*1000;
    const age=performance.now()-sampledAt;
    if(age < -250 || age > 500)return;
    window.TulayDriveMap?.recordLocalizedPose?.(key,pose,sampledAt);
  },
  confirmedLocalizationFresh(){
    const gateway=this.liveValue?.gateway,p=this.value?.pose;
    const elapsed=(performance.now()-(this.receivedAt ?? -Infinity))/1000;
    return Boolean(this.savedMap && this.savedMatches(this.liveValue) && !this.transportDelayed &&
      this.value?.data_ready && gateway?.available && gateway.readiness?.localization_converged &&
      gateway.localization?.operator_confirmed && p?.frame_id==='map' && Number.isFinite(p.age_s) &&
      p.age_s+elapsed<=.5 && elapsed>=0);
  },
  localizationNotice(alignment){
    const message=(key,text,tone='info',hidden=false)=>({key,text,tone,hidden});
    if(!this.savedMap)return message('none','', 'info',true);
    if(this.pickingAlignment)return message('display_pick','正在调整网页显示位置；这不会设置 AMCL。');
    const g=this.liveValue?.gateway,r=g?.readiness,loc=g?.localization;
    const same=g?.active_map?.map_id===this.savedMap.id && g?.active_map?.map_revision===this.savedMap.revision;
    if(!g || !same || !r?.map_loaded){
      this.displayGapSince=null;
      return message('map_open','地图已打开，仅用于查看。下一步：在“定位”中点击“1. 加载地图并定位（开启 AMCL）”。');
    }
    const now=performance.now(),pollAge=(now-(this.receivedAt ?? now))/1000;
    if(!g.available || pollAge>1.5)return message('connection','定位状态更新中，请检查网页连接；暂时不能确认定位。','warning');
    if(!r.inputs_ready)return message('inputs','扫描、里程计或 TF 尚未就绪，请先恢复传感器输入。','warning');
    if(!loc?.initialized)return message('initialization','AMCL 已启动。下一步：选择 2A 设置粗定位，或 2B 全局重定位，两者任选其一。');
    if(!loc.covariance_ok || !loc.scan_alignment?.passes){
      this.displayGapSince=null;
      return loc.method==='global'?
        message('global_search','AMCL 正在全局搜索，尚未匹配。知道大概位置时，建议选择 2A 设置粗定位；匹配前不能确认实车位姿。'):
        message('matching','粗定位已提交，正在匹配。请检查初始位置和车头方向，扫描贴合并停稳后再确认。');
    }
    if(!loc.stable)return message('stabilizing','扫描已匹配。请停车并等待位置稳定，再核对实车位姿。');
    if(!loc.operator_confirmed)return message('confirmation','定位匹配已通过。下一步：核对实车位置与车头方向，点击“3. 核对并确认实车位姿”。');
    if(this.confirmedLocalizationFresh() && alignment && !alignment.stale && !alignment.manual){
      this.displayGapSince=null;return message('ready','AMCL 定位已确认。','info',true);
    }
    this.displayGapSince ??= now;
    // A short drawing-only gap must not repeatedly insert/remove a warning row.
    const delayed=now-this.displayGapSince>=1500;
    const text=this.confirmedLocalizationFresh()?'AMCL 定位已确认；网页坐标叠加正在同步。':'定位或网页叠加数据暂时未更新，请等待新鲜数据。';
    return message('display_sync',text,'warning',!delayed);
  },
  forDisplay(value){
    if(!this.savedMap)return value;
    const matched=this.savedMatches(value);
    return {...value,map:this.savedMap,pose:matched?value.pose:null,scan:matched?value.scan:null,
      data_ready:matched && value.data_ready,reasons:matched?value.reasons:['当前定位未关联此保存地图']};
  },
  setMode(mode){
    mode=['cloud','map','grid'].includes(mode)?mode:'cloud';
    this.mode=mode;this.byId('mapRenderMode').value=mode;
    if(mode!=='grid')this.encoderOnly=false;
    this.byId('navViewTitle').textContent=this.savedMap?this.savedMap.name:'驾驶地图';
    this.byId('navViewTag').textContent=mode==='grid'?'网格':mode==='map'?'地图':'点云 / 地图';
    if(this.wantsCloud() && this.active)this.pollCloud();else{clearTimeout(this.cloudTimer);this.cloudRequest?.abort();}
    this.draw();return true;
  },
  async pollCloud(){
    if(!this.active || !this.wantsCloud() || this.cloudBusy)return;
    if(this.busy){clearTimeout(this.cloudTimer);this.cloudTimer=setTimeout(()=>this.pollCloud(),80);return;}
    clearTimeout(this.cloudTimer);this.cloudBusy=true;const epoch=this.epoch,start=performance.now();this.cloudRequest=new AbortController();
    const timeout=setTimeout(()=>this.cloudRequest?.abort(),1400);
    try{
      const response=await fetch('/api/v1/navigation/pointcloud',{signal:this.cloudRequest.signal,cache:'no-store',priority:'low'});
      if(!response.ok)throw new Error('点云读取失败');const value=await response.json();
      if(epoch===this.epoch && this.wantsCloud() && value.available){value.age_s+=(performance.now()-start)/1000;this.cloud=value;this.cloudAt=performance.now();this.draw();}
    }catch(_){}finally{clearTimeout(timeout);this.cloudBusy=false;if(this.active && this.wantsCloud())this.cloudTimer=setTimeout(()=>this.pollCloud(),500);}
  },
  async poll(){
    if(!this.active || this.busy || typeof authenticated==='undefined' || !authenticated)return;
    if(this.cloudBusy){clearTimeout(this.timer);this.timer=setTimeout(()=>this.poll(),50);return;}
    this.busy=true;const epoch=this.epoch,started=performance.now();this.request=new AbortController();
    const timeout=setTimeout(()=>this.request?.abort(),1400);
    try{
      const points=this.mode==='map' && this.byId('navShowScan').checked!==false;
      const response=await fetch('/api/v1/navigation/status?scan_points='+(points?'1':'0'),{signal:this.request.signal,cache:'no-store',priority:'low'});
      if(!response.ok)throw new Error('地图数据服务暂不可用');const value=await response.json();
      if(epoch!==this.epoch)return;
      const received=performance.now(),latency=(received-started)/1000;
      for(const key of ['pose','scan'])if(value[key]){
        if(!Number.isFinite(value[key].age_s) || value[key].age_s+latency>.5)value[key]=null;else value[key].age_s+=latency;
      }
      for(const row of value.checks || [])if(Number.isFinite(row.age_s))row.age_s+=latency;
      this.liveValue=value;
      const sourceReference=value.map?.source_reference;
      if(sourceReference && this.liveSourceReference && sourceReference!==this.liveSourceReference)this.lastDisplayAlignment=null;
      if(sourceReference)this.liveSourceReference=sourceReference;
      if(this.manualAlignment && this.savedMatches(value) && value.data_ready){this.manualAlignment=null;this.lastDisplayAlignment=null;}
      this.value=this.forDisplay(value);this.receivedAt=received;this.transportDelayed=false;
      if(value.map && !this.savedMap && !this.encoderOnly && this.frameMode!=='map' && window.TulayDriveMap?.changeFrame(true)!==false){
        this.frameMode='map';this.fitPending=true;this.mapAnchor=null;
      }
      window.TulayH7?.update(value.gateway);
      if(this.value.pose){this.lastPose={...this.value.pose};this.lastPoseAt=received;}
      this.recordMapTrail();
      if(!this.savedMap && !this.encoderOnly && value.gateway?.readiness?.map_loaded)
        void window.TulayMapManager?.restoreWorkspace(value.gateway.active_map);
      this.paint(this.value);this.loadMap(this.value.map);window.TulayDriveMap?.navigationChanged();this.draw();
    }catch(error){
      if(epoch===this.epoch){
        this.transportDelayed=true;
        this.draw();this.paint(this.value);
      }
    }
    finally{clearTimeout(timeout);this.busy=false;if(this.active)this.timer=setTimeout(()=>this.poll(),Math.max(80,this.pollDelay()-(performance.now()-started)));}
  },
  paint(value){
    this.byId('navViewUpdated').textContent=this.mapError?'地图更新延迟 · 保留上一版地图':this.transportDelayed?'连接延迟 · 保留地图，检查数据年龄':value?'更新于 '+new Date().toLocaleTimeString():'等待ROS数据';
  },
  checks(container,checks){
    const rows=checks || [{id:'bridge',label:'ROS 数据连接',ok:false}],signature=rows.map(r=>r.id || r.label).join('|');
    let view=this.checkViews.get(container);
    if(!view || view.signature!==signature){
      container.replaceChildren();view={signature,items:[]};
      for(const row of rows){
        const item=document.createElement('div'),name=document.createElement('span'),result=document.createElement('b');
        name.textContent=row.label;item.append(name,result);container.append(item);view.items.push({item,name,result});
      }
      this.checkViews.set(container,view);
    }
    for(let i=0;i<rows.length;i++){
      const row=rows[i],{item,name,result}=view.items[i],text=row.ok?'就绪':'未就绪';
      item.className='navigation-check '+(row.ok?'check-ok':'check-warn');
      if(name.textContent!==row.label)name.textContent=row.label;
      if(result.textContent!==text)result.textContent=text;
      item.title=row.reason || (Number.isFinite(row.age_s)?'距今 '+Math.round(row.age_s*1000)+' ms':'');
    }
  },
  diagnostics(value){
    const gateway=value?.gateway,ready=gateway?.readiness;
    this.byId('diagnosticNavigation').textContent=ready?.can_send_goal?'地图导航已就绪':ready?.reasons?.join('；') || value?.reasons?.join('；') || 'ROS 网关未连接';
    this.checks(this.byId('diagnosticNavigationChecks'),value?.checks);
  },
  loadMap(map){
    if(!map)return;
    this.byId('navMapInfo').textContent=map.width+' × '+map.height+' 栅格 · '+map.resolution_m.toFixed(3)+' m/格 · '+map.frame_id;
    const key=map.image_url || 'ros:'+map.version;
    if(key===this.imageKey || key===this.loadingKey)return;
    if(this.failedKey===key && performance.now()<(this.nextImageRetry || 0))return;
    this.loadingKey=key;const img=new Image();
    img.onload=()=>{
      if(this.loadingKey!==key)return;
      const first=(this.imageMap?.id || 'ros')!==(map.id || 'ros');
      this.image=img;this.imageMap=map;this.version=map.version;this.loadingKey=null;this.imageKey=key;this.mapError=false;
      this.byId('navMapVersion').textContent='地图版本 '+map.version.slice(0,10);
      if(this.frameMode==='map' && (first || this.fitPending)){this.fitPending=false;this.fit();}else this.draw();
    };
    img.onerror=()=>{if(this.loadingKey!==key)return;this.loadingKey=null;this.failedKey=key;this.nextImageRetry=performance.now()+1000;this.mapError=true;this.byId('navViewUpdated').textContent='地图更新延迟 · 保留上一版';};
    img.src=map.image_url || '/api/v1/maps/current/image?version='+encodeURIComponent(map.version);
  },
  transform(point,frame){const c=Math.cos(frame.yaw),s=Math.sin(frame.yaw);return {x:frame.x+c*point[0]-s*point[1],y:frame.y+s*point[0]+c*point[1]};},
  align(source,target){const yaw=target.yaw_rad-source.yaw_rad,c=Math.cos(yaw),s=Math.sin(yaw);return {x:target.x_m-c*source.x_m+s*source.y_m,y:target.y_m-s*source.x_m-c*source.y_m,yaw};},
  alignment(view,requireReady=true){
    if(this.manualAlignment && (this.manualAlignment.key!==this.savedKey() || this.manualAlignment.process!==view?.process))this.manualAlignment=null;
    const manual=this.manualAlignment;
    if(manual && this.frameMode==='map' && view?.fresh && this.image && this.imageMap?.id===this.savedMap?.id && this.imageMap?.revision===this.savedMap?.revision)
      return {...manual.frame,manual:true};
    const p=this.value?.pose,elapsed=(performance.now()-(this.receivedAt ?? -Infinity))/1000;
    if(this.frameMode!=='map' || (requireReady && !this.value?.data_ready) || !this.value?.map || !p || p.frame_id!=='map' || this.transportDelayed ||
       !Number.isFinite(p.age_s) || p.age_s+elapsed>.5 || !view?.fresh)return null;
    if(this.savedMap && (!this.savedMatches(this.liveValue) || this.imageMap?.id!==this.savedMap.id || this.imageMap?.revision!==this.savedMap.revision))return null;
    if(!this.image || !this.imageMap || (!this.savedMap && this.imageMap.id))return null;
    const wheel=view.poseAt(this.receivedAt-p.age_s*1000);
    return wheel?this.align(p,wheel):null;
  },
  displayAlignment(view){
    const active=this.liveValue?.gateway?.active_map;
    if(this.savedMap && active && (active.map_id!==this.savedMap.id || active.map_revision!==this.savedMap.revision)){
      this.lastDisplayAlignment=null;return null;
    }
    const frame=this.alignment(view,false),key=this.displayKey(),now=performance.now();
    if(frame){
      // A newly synchronized pose ends a display gap immediately. Requiring a
      // continuous 600 ms recovery kept this banner latched across short gaps.
      this.lastDisplayAlignment={frame,key,process:view.process,at:now};
      return frame;
    }
    const previous=this.lastDisplayAlignment;
    // Keep a display-only map/odom relationship across missing localization.
    // Motion conversion still uses the strict, fresh control alignment above.
    if(previous && previous.key===key && previous.process===view?.process){
      return {...previous.frame,stale:true,estimated:true,staleForMs:now-previous.at};
    }
    return null;
  },
  canOverlay(){const view=window.TulayDriveMap?.view();return Boolean(view && ('controlAlignment' in view?view.controlAlignment:this.alignment(view)));},
  wheelToMap(x,y,yaw,view){
    const frame=view && 'mapAlignment' in view?view.mapAlignment:this.alignment(view);if(!frame)return null;
    const c=Math.cos(frame.yaw),s=Math.sin(frame.yaw),dx=x-frame.x,dy=y-frame.y,a=yaw-frame.yaw;
    return {x:c*dx+s*dy,y:-s*dx+c*dy,yaw:Math.atan2(Math.sin(a),Math.cos(a))};
  },
  mapToWheel(x,y,yaw,view){
    const frame=view && 'controlAlignment' in view?view.controlAlignment:this.alignment(view);if(!frame)return null;
    const p=this.transform([x,y],frame),a=yaw+frame.yaw;
    return {x_m:p.x,y_m:p.y,yaw_rad:Math.atan2(Math.sin(a),Math.cos(a))};
  },
  mapBasis(view){
    if(!this.imageMap || !this.image)return null;
    if(this.frameMode==='map')return this.savedMap ? (this.imageMap.id===this.savedMap.id?{x:0,y:0,yaw:0}:null) : (!this.imageMap.id?{x:0,y:0,yaw:0}:null);
    if(this.imageMap.id)return null;
    const p=this.value?.pose;
    if(p && p.frame_id==='map'){
      const wheel=view.poseAt(this.receivedAt-p.age_s*1000);
      if(wheel)this.mapAnchor={...this.align(p,wheel),process:view.process};
    }
    return this.mapAnchor?.process===view.process?this.mapAnchor:null;
  },
  cloudBasis(view){
    if(!this.cloud || this.cloud.frame_id!=='base_footprint')return null;
    const age=this.cloud.age_s+(performance.now()-this.cloudAt)/1000;
    if(!this.cloud.anchor && age<=1){const wheel=view.poseAt(this.cloudAt-this.cloud.age_s*1000);if(wheel)this.cloud.anchor={x:wheel.x_m,y:wheel.y_m,yaw:wheel.yaw_rad,process:view.process};}
    return this.cloud.anchor?.process===view.process?this.cloud.anchor:null;
  },
  renderBackground(ctx,view,project,w,h){
    this.expireData();const rawScreen=p=>{const d=view.toDisplay(p.x,p.y);return d?project(d.x,d.y):null;};
    const mapScreen=p=>this.frameMode==='map'?project(p.x,p.y):rawScreen(p);
    let mapShown=false,cloudCount=0,cloudFresh=false;const frame=this.mapBasis(view),m=this.imageMap;
    if(this.mode!=='grid' && frame){
      const p=this.transform([m.origin.x_m,m.origin.y_m],frame),screen=mapScreen(p),angle=m.origin.yaw_rad+frame.yaw-view.originYaw;
      ctx.save();ctx.globalAlpha=this.savedMap?1:.58;ctx.translate(...screen);ctx.rotate(-angle);ctx.translate(0,-m.height*m.resolution_m*view.scale);
      ctx.scale(m.resolution_m*view.scale,m.resolution_m*view.scale);ctx.imageSmoothingEnabled=false;ctx.drawImage(this.image,0,0);ctx.restore();mapShown=true;
    }
    const alignment=this.frameMode==='map'?(view.mapAlignment || this.displayAlignment(view)):null;
    const cloudFrame=this.cloudBasis(view),age=this.cloud?this.cloud.age_s+(performance.now()-this.cloudAt)/1000:Infinity;
    if(this.wantsCloud() && cloudFrame && age<=5 && (this.frameMode!=='map' || alignment)){
      ctx.save();cloudFresh=age<=1 && !alignment?.stale;ctx.globalAlpha=cloudFresh ? .85 : .25;
      for(const [x,y,z] of this.cloud.points){const s=rawScreen(this.transform([x,y],cloudFrame));if(!s || s[0]<0 || s[0]>w || s[1]<0 || s[1]>h)continue;
        ctx.fillStyle=cloudFresh?(this.cloud.kind==='laser_scan_2d'?'#178cc5':z<.2?'#b88237':z>1.3?'#8771c3':'#178cc5'):'#87929d';ctx.fillRect(s[0]-1,s[1]-1,2.4,2.4);cloudCount++;
      }ctx.restore();
    }
    if(this.mode!=='grid' && !this.wantsCloud() && frame && Array.isArray(this.value?.scan?.points) && this.byId('navShowScan').checked && !alignment?.manual && (this.frameMode!=='map' || alignment)){
      ctx.fillStyle='#e87330';for(const [x,y] of this.value.scan.points){const s=mapScreen(this.transform([x,y],frame));ctx.fillRect(s[0]-1,s[1]-1,2,2);}
    }
    const aligned=this.frameMode==='map' && Boolean(alignment),confirmed=this.confirmedLocalizationFresh();
    const status=confirmed && (alignment?.stale || !aligned)?'AMCL 定位已确认 · 网页里程计对齐更新中':alignment?.stale?'定位数据或显示对齐更新中 · 保留上次位置估计':alignment?.manual?'手动显示对齐 · 正式导航需 AMCL 定位':this.frameMode==='map' && !aligned?(!mapShown?'等待地图数据':this.savedMap && !this.savedMatches(this.liveValue)?'地图未关联当前位置，请加载地图定位':'地图已显示 · 等待新鲜地图定位与里程计对齐'):this.mode==='grid'?'里程计网格':[
      mapShown?(this.value?.pose?(this.savedMap?'保存地图已对齐':'建图地图已对齐'):'保留上次地图对齐'):'等待地图定位对齐',
      this.wantsCloud()?(cloudFrame && age<=5?(this.cloud.sources?.join(' + ') || '点云')+' · '+this.cloud.points.length+' 点 · '+(cloudFresh?Math.round(age*1000)+' ms':'点云已过期'):this.cloud && age<=1?'等待里程计与点云对齐':'等待新鲜点云'):null].filter(Boolean).join(' · ');
    const overlay=this.savedMap && window.TulayConsole?.savedMapOverlayText?.(view);
    const layerStatus=overlay==='定位叠加' && mapShown && this.mode!=='grid'
      ? '保存地图 · 定位叠加' : status;
    const layerLabel=this.byId('driveLayerStatus');
    if(layerLabel.textContent!==layerStatus)layerLabel.textContent=layerStatus;
    this.byId('viewCurrentMapping').disabled=!this.liveValue?.map;this.byId('clearDisplayAlignment').disabled=!this.manualAlignment && !this.pickingAlignment;
    const cursor=this.byId('navCursor');
    if(this.frameMode==='map' && /^(保存地图|实时地图) map 坐标 · /.test(cursor.textContent))
      cursor.textContent=(this.savedMap?'保存地图':'实时地图')+' map 坐标 · '+(this.canOverlay()?'定位已对齐，可开启选点':confirmed?'AMCL 已确认，显示对齐更新中':aligned?'显示对齐保留，请检查定位状态':'等待定位关联');
    if(this.savedMap){this.byId('mapEmpty').classList.toggle('hidden',mapShown);this.byId('mapEmpty').textContent='正在打开保存地图';}
    return {mapShown,cloudCount,cloudFresh};
  },
  fit(){
    const drive=window.TulayDriveMap;if(!drive)return;
    const view=drive.view(),frame=this.mapBasis(view),m=this.imageMap;
    if(frame && m){const a=m.origin.yaw_rad,c=Math.cos(a),s=Math.sin(a),x=m.origin.x_m,y=m.origin.y_m,w=m.width*m.resolution_m,h=m.height*m.resolution_m;
      const corners=[[0,0],[w,0],[0,h],[w,h]].map(([u,v])=>this.transform([x+c*u-s*v,y+s*u+c*v],frame));
      if(this.frameMode==='map')drive.fitDisplayPoints(corners.map(p=>[p.x,p.y]));else drive.fitRawPoints(corners.map(p=>[p.x,p.y]));
    }else if(this.wantsCloud()){
      const cloudFrame=this.cloudBasis(view);if(cloudFrame && this.cloud.age_s+(performance.now()-this.cloudAt)/1000<=1)drive.fitRawPoints(this.cloud.points.map(p=>{const v=this.transform(p,cloudFrame);return [v.x,v.y];}));
    }
  },
  draw(){this.expireData();window.TulayDriveMap?.draw();if(this.active && !this.expireTimer)this.expireTimer=setTimeout(()=>{this.expireTimer=null;this.draw();},150);},
  expireData(){
    const elapsed=(performance.now()-(this.receivedAt ?? -Infinity))/1000;let expired=false;
    for(const key of ['pose','scan'])if(this.value?.[key] && this.value[key].age_s+elapsed>.5){this.value[key]=null;expired=true;}
    for(const row of this.value?.checks || [])if(row.ok && Number.isFinite(row.age_s) && row.age_s+elapsed>(row.max_age_s ?? (row.id==='bridge'?1.5:.5))){row.ok=false;expired=true;}
    if(expired){this.value.data_ready=false;const message='等待更新：位姿、扫描或状态已过期';if(!this.value.reasons.includes(message))this.value.reasons.push(message);this.paint(this.value);window.TulayDriveMap?.navigationChanged();}
  }
};
window.TulayNavigation.setup();
