'use strict';
// Read-only ROS layers rendered on the existing wheel-odometry driving canvas.
window.TulayNavigation={
  active:false,busy:false,timer:null,epoch:0,request:null,value:null,image:null,version:null,
  mode:'cloud',savedMap:null,liveValue:null,cloud:null,cloudBusy:false,mapAnchor:null,
  byId(id){return document.getElementById(id);},
  setup(){
    this.checkViews=new WeakMap();
    this.byId('navFitMap').addEventListener('click',()=>this.fit());
    for(const id of ['navShowScan','navShowRobot'])this.byId(id).addEventListener('change',()=>this.draw());
    document.addEventListener('visibilitychange',()=>{if(document.hidden)this.deactivate();else if(window.TulayConsole.view==='drive')this.activate();});
    setTimeout(()=>{if(typeof authenticated!=='undefined' && authenticated && window.TulayConsole.view==='drive')this.activate();},0);
  },
  wantsCloud(){return this.mode==='cloud' && !this.savedMap;},
  activate(){if(this.active)return;this.active=true;this.resize();this.poll();if(this.wantsCloud())this.pollCloud();},
  deactivate(){this.active=false;this.epoch++;clearTimeout(this.timer);clearTimeout(this.expireTimer);clearTimeout(this.cloudTimer);this.request?.abort();this.cloudRequest?.abort();},
  resize(){window.TulayDriveMap?.resize();},
  resetFrame(){this.mapAnchor=null;if(this.cloud)this.cloud.anchor=null;},
  selectSaved(map){
    const changed=(this.savedMap?.id || null)!==(map?.id || null);
    if(changed && window.TulayDriveMap?.changeFrame(Boolean(map))===false)return false;
    if(map && !this.savedMap)this.liveMode=this.mode;
    this.savedMap=map;this.lastPose=null;
    this.byId('returnLiveMap').classList.toggle('hidden',!map);
    this.byId('navCursor').textContent=map?'保存地图 map 坐标 · 离线查看，选点运动关闭':'坐标：编码器里程计 · 开启选点后点击即移动';
    this.setMode(map?'map':this.liveMode || 'cloud');
    const live=this.liveValue || {map:null,pose:null,scan:null,checks:[],reasons:[],data_ready:false};
    this.value=this.forDisplay(live);this.paint(this.value);this.loadMap(this.value.map);
    window.TulayDriveMap?.refresh();this.draw();return true;
  },
  forDisplay(value){return this.savedMap?{...value,map:this.savedMap,pose:null,scan:null,data_ready:false,reasons:['保存地图离线查看；返回实时驾驶视图后可选点运动']}:value;},
  setMode(mode){
    mode=['cloud','map','grid'].includes(mode)?mode:'cloud';
    if(mode!=='map' && this.savedMap && !this.selectSaved(null))return false;
    this.mode=mode;this.byId('mapRenderMode').value=mode;
    this.byId('navViewTitle').textContent=this.savedMap?this.savedMap.name+' · 离线查看':'驾驶地图';
    this.byId('navViewTag').textContent=this.savedMap?'离线':mode==='grid'?'网格':mode==='map'?'建图背景':'点云 / 建图';
    if(this.wantsCloud() && this.active)this.pollCloud();else{clearTimeout(this.cloudTimer);this.cloudRequest?.abort();}
    this.draw();return true;
  },
  async pollCloud(){
    if(!this.active || !this.wantsCloud() || this.cloudBusy)return;
    clearTimeout(this.cloudTimer);this.cloudBusy=true;const epoch=this.epoch,start=performance.now();this.cloudRequest=new AbortController();
    const timeout=setTimeout(()=>this.cloudRequest?.abort(),1400);
    try{
      const response=await fetch('/api/v1/navigation/pointcloud',{signal:this.cloudRequest.signal,cache:'no-store'});
      if(!response.ok)throw new Error('点云读取失败');const value=await response.json();
      if(epoch===this.epoch && this.wantsCloud() && value.available){value.age_s+=(performance.now()-start)/1000;this.cloud=value;this.cloudAt=performance.now();this.draw();}
    }catch(_){}finally{clearTimeout(timeout);this.cloudBusy=false;if(this.active && this.wantsCloud())this.cloudTimer=setTimeout(()=>this.pollCloud(),500);}
  },
  async poll(){
    if(!this.active || this.busy || typeof authenticated==='undefined' || !authenticated)return;
    this.busy=true;const epoch=this.epoch,started=performance.now();this.request=new AbortController();
    const timeout=setTimeout(()=>this.request?.abort(),1400);
    try{
      const response=await fetch('/api/v1/navigation/status',{signal:this.request.signal,cache:'no-store'});
      if(!response.ok)throw new Error('地图数据服务暂不可用');const value=await response.json();
      if(epoch!==this.epoch)return;
      const received=performance.now(),latency=(received-started)/1000;
      for(const key of ['pose','scan'])if(value[key]){
        if(!Number.isFinite(value[key].age_s) || value[key].age_s+latency>.5)value[key]=null;else value[key].age_s+=latency;
      }
      for(const row of value.checks || [])if(Number.isFinite(row.age_s))row.age_s+=latency;
      this.liveValue=value;this.value=this.forDisplay(value);this.receivedAt=received;this.transportDelayed=false;
      if(this.value.pose){this.lastPose={...this.value.pose};this.lastPoseAt=received;}
      this.paint(this.value);this.loadMap(this.value.map);this.draw();
    }catch(error){if(epoch===this.epoch){this.transportDelayed=true;this.draw();this.paint(this.value);}}
    finally{clearTimeout(timeout);this.busy=false;if(this.active)this.timer=setTimeout(()=>this.poll(),Math.max(0,100-(performance.now()-started)));}
  },
  paint(value){
    const p=value?.pose;
    const shown=p || this.lastPose;
    this.byId('navReadinessLabel').textContent=this.savedMap?'保存地图 · 离线查看':value?.data_ready && p?'定位数据就绪 · 只读':'定位数据未就绪';
    this.byId('navReadinessHint').textContent=(this.transportDelayed?'网页更新延迟，保留最后有效显示；':'')+(value?.reasons?.join('；') || 'ROS数据连接不可用；不会显示过期位姿');
    this.byId('navPoseX').textContent=shown?shown.x_m.toFixed(3)+' m':'--';
    this.byId('navPoseY').textContent=shown?shown.y_m.toFixed(3)+' m':'--';
    this.byId('navPoseYaw').textContent=shown?(shown.yaw_rad*180/Math.PI).toFixed(1)+' °':'--';
    for(const id of ['navPoseX','navPoseY','navPoseYaw'])this.byId(id).className=!p && shown?'position-stale':'';
    this.byId('navPoseAge').textContent=p?'位姿距今 '+Math.round(p.age_s*1000)+' ms · map 坐标':shown?
      '上次位置（已过期）· 当前无新鲜定位，不用于运动':'尚未收到有效地图位姿';
    this.checks(this.byId('navReadinessChecks'),value?.checks);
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
    this.byId('diagnosticNavigation').textContent=value?.data_ready?'定位数据就绪；导航执行尚未开放':value?.reasons?.join('；') || 'ROS数据服务尚未接入';
    this.checks(this.byId('diagnosticNavigationChecks'),value?.checks);
  },
  loadMap(map){
    if(!map)return;
    this.byId('navMapInfo').textContent=map.width+' × '+map.height+' 栅格 · '+map.resolution_m.toFixed(3)+' m/格 · '+map.frame_id;
    this.byId('navMapResolution').textContent=map.resolution_m.toFixed(3)+' m';
    const key=map.image_url || 'ros:'+map.version;
    if(key===this.imageKey || key===this.loadingKey)return;
    if(this.failedKey===key && performance.now()<(this.nextImageRetry || 0))return;
    this.loadingKey=key;const img=new Image();
    img.onload=()=>{
      if(this.loadingKey!==key)return;
      const first=(this.imageMap?.id || 'ros')!==(map.id || 'ros');
      this.image=img;this.imageMap=map;this.version=map.version;this.loadingKey=null;this.imageKey=key;this.mapError=false;
      this.byId('navMapVersion').textContent='地图版本 '+map.version.slice(0,10);
      if(first && this.savedMap)this.fit();else this.draw();
    };
    img.onerror=()=>{if(this.loadingKey!==key)return;this.loadingKey=null;this.failedKey=key;this.nextImageRetry=performance.now()+1000;this.mapError=true;this.byId('navViewUpdated').textContent='地图更新延迟 · 保留上一版';};
    img.src=map.image_url || '/api/v1/maps/current/image?version='+encodeURIComponent(map.version);
  },
  transform(point,frame){const c=Math.cos(frame.yaw),s=Math.sin(frame.yaw);return {x:frame.x+c*point[0]-s*point[1],y:frame.y+s*point[0]+c*point[1]};},
  align(source,target){const yaw=target.yaw_rad-source.yaw_rad,c=Math.cos(yaw),s=Math.sin(yaw);return {x:target.x_m-c*source.x_m+s*source.y_m,y:target.y_m-s*source.x_m-c*source.y_m,yaw};},
  mapBasis(view){
    if(!this.imageMap || !this.image)return null;
    if(this.savedMap)return this.imageMap.id===this.savedMap.id?{x:0,y:0,yaw:0}:null;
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
    this.expireData();const rawScreen=p=>{const d=view.toDisplay(p.x,p.y);return project(d.x,d.y);};
    let mapShown=false,cloudCount=0,cloudFresh=false;const frame=this.mapBasis(view),m=this.imageMap;
    if(this.mode!=='grid' && frame){
      const p=this.transform([m.origin.x_m,m.origin.y_m],frame),screen=rawScreen(p),angle=m.origin.yaw_rad+frame.yaw-view.originYaw;
      ctx.save();ctx.globalAlpha=this.savedMap?1:.58;ctx.translate(...screen);ctx.rotate(-angle);ctx.translate(0,-m.height*m.resolution_m*view.scale);
      ctx.scale(m.resolution_m*view.scale,m.resolution_m*view.scale);ctx.imageSmoothingEnabled=false;ctx.drawImage(this.image,0,0);ctx.restore();mapShown=true;
    }
    const cloudFrame=this.cloudBasis(view),age=this.cloud?this.cloud.age_s+(performance.now()-this.cloudAt)/1000:Infinity;
    if(this.wantsCloud() && cloudFrame && age<=5){
      ctx.save();cloudFresh=age<=1;ctx.globalAlpha=cloudFresh ? .85 : .25;
      for(const [x,y,z] of this.cloud.points){const s=rawScreen(this.transform([x,y],cloudFrame));if(s[0]<0 || s[0]>w || s[1]<0 || s[1]>h)continue;
        ctx.fillStyle=cloudFresh?(this.cloud.kind==='laser_scan_2d'?'#178cc5':z<.2?'#b88237':z>1.3?'#8771c3':'#178cc5'):'#87929d';ctx.fillRect(s[0]-1,s[1]-1,2.4,2.4);cloudCount++;
      }ctx.restore();
    }
    if(!this.savedMap && this.mode!=='grid' && frame && this.value?.scan && this.byId('navShowScan').checked){
      ctx.fillStyle='#e87330';for(const [x,y] of this.value.scan.points){const s=rawScreen(this.transform([x,y],frame));ctx.fillRect(s[0]-1,s[1]-1,2,2);}
    }
    const status=this.savedMap?'离线地图 · 运动选点已关闭':this.mode==='grid'?'里程计网格':[
      mapShown?(this.value?.pose?'建图地图已对齐':'保留上次地图对齐'):'等待地图定位对齐',
      this.wantsCloud()?(cloudFrame && age<=5?(this.cloud.sources?.join(' + ') || '点云')+' · '+this.cloud.points.length+' 点 · '+(cloudFresh?Math.round(age*1000)+' ms':'点云已过期'):this.cloud && age<=1?'等待里程计与点云对齐':'等待新鲜点云'):null].filter(Boolean).join(' · ');
    this.byId('driveLayerStatus').textContent=status;
    if(this.savedMap){this.byId('mapEmpty').classList.toggle('hidden',mapShown);this.byId('mapEmpty').textContent='正在打开保存地图';}
    return {mapShown,cloudCount,cloudFresh};
  },
  fit(){
    const drive=window.TulayDriveMap;if(!drive)return;
    const view=drive.view(),frame=this.mapBasis(view),m=this.imageMap;
    if(frame && m){const a=m.origin.yaw_rad,c=Math.cos(a),s=Math.sin(a),x=m.origin.x_m,y=m.origin.y_m,w=m.width*m.resolution_m,h=m.height*m.resolution_m;
      const corners=[[0,0],[w,0],[0,h],[w,h]].map(([u,v])=>this.transform([x+c*u-s*v,y+s*u+c*v],frame));drive.fitRawPoints(corners.map(p=>[p.x,p.y]));
    }else if(this.wantsCloud()){
      const cloudFrame=this.cloudBasis(view);if(cloudFrame && this.cloud.age_s+(performance.now()-this.cloudAt)/1000<=1)drive.fitRawPoints(this.cloud.points.map(p=>{const v=this.transform(p,cloudFrame);return [v.x,v.y];}));
    }
  },
  draw(){this.expireData();window.TulayDriveMap?.draw();clearTimeout(this.expireTimer);if(this.active)this.expireTimer=setTimeout(()=>this.draw(),150);},
  expireData(){
    const elapsed=(performance.now()-(this.receivedAt ?? -Infinity))/1000;let expired=false;
    for(const key of ['pose','scan'])if(this.value?.[key] && this.value[key].age_s+elapsed>.5){this.value[key]=null;expired=true;}
    for(const row of this.value?.checks || [])if(row.ok && Number.isFinite(row.age_s) && row.age_s+elapsed>(row.max_age_s ?? (row.id==='bridge'?1.5:.5))){row.ok=false;expired=true;}
    if(expired){this.value.data_ready=false;const message='等待更新：位姿、扫描或状态已过期';if(!this.value.reasons.includes(message))this.value.reasons.push(message);this.paint(this.value);}
  }
};
window.TulayNavigation.setup();
