'use strict';
// One map-bound navigation task model and one editor shared by both workspaces.
window.TulayMapManager={
  maps:[],map:null,image:null,points:[],tasks:[],steps:[],stepOptions:[],strokes:[],pointId:null,taskId:null,
  camera:{x:0,y:0,scale:40},drag:null,active:false,picking:false,taskDirty:false,selectedStep:0,
  byId(id){return document.getElementById(id);},
  async attempt(action){try{return await action();}catch(error){toast(error.message);return null;}},
  button(text,action){const b=document.createElement('button');b.type='button';b.textContent=text;b.addEventListener('click',()=>this.attempt(action));return b;},
  key(map=this.map){return map?map.id+':'+map.revision:'';},
  nameKey(value){return String(value).normalize('NFKC').trim().replace(/\s+/g,' ').toLowerCase();},
  editingBlocked(){return Boolean(this.savePromise || window.TulayH7?.activeJob || window.TulayNavigation?.liveValue?.gateway?.active_job);},
  locked(){return Boolean(this.pointWrites || this.editingBlocked());},
  editable(){return Boolean(this.map && this.map.revision===(this.map.latest_revision ?? this.map.revision) && !this.editingBlocked());},
  mapOnDrive(){return Boolean(this.map && this.key()===this.key(window.TulayNavigation?.savedMap));},
  id(){return Array.from({length:32},()=>Math.floor(Math.random()*16).toString(16)).join('');},
  setup(){
    this.canvas=this.byId('managerMap');this.ctx=this.canvas.getContext('2d');
    new ResizeObserver(()=>this.resize()).observe(this.canvas);
    this.byId('saveMap').addEventListener('click',()=>this.attempt(()=>this.openSaveDialog()));
    this.byId('saveMapSource').addEventListener('change',()=>this.paintSaveSource());
    this.byId('cancelSaveMap').addEventListener('click',()=>this.byId('saveMapPanel').classList.add('hidden'));
    this.byId('confirmSaveMap').addEventListener('click',()=>this.attempt(()=>this.saveCurrent()));
    this.byId('openMap').addEventListener('click',()=>this.attempt(async()=>{await this.refreshCatalog();this.byId('openMapPanel').classList.remove('hidden');}));
    this.byId('cancelOpenMap').addEventListener('click',()=>this.byId('openMapPanel').classList.add('hidden'));
    this.byId('importRosMap').addEventListener('click',()=>this.attempt(async()=>{
      const filename=this.byId('rosMapSelect').value;if(!filename)throw new Error('请先选择主控板上的 ROS 地图');
      const result=await api('/api/v1/maps/import',{filename,request_id:'import_'+this.id()});await this.refreshCatalog();
      this.byId('driveMapSelect').value=result.map.id;window.TulayNavigation.selectSaved(result.map);
      toast('地图副本已导入；加载定位需另行操作');
    }));
    this.byId('confirmOpenMap').addEventListener('click',()=>this.attempt(async()=>{
      const identity=this.byId('driveMapSelect').value;if(!identity)throw new Error('请先选择地图');
      const value=await api('/api/v1/maps/'+identity);
      if(window.TulayNavigation.selectSaved(value.map))this.byId('openMapPanel').classList.add('hidden');
    }));
    this.byId('returnLiveMap').addEventListener('click',()=>{if(window.TulayNavigation.selectSaved(null)){try{localStorage.removeItem('tulay-last-task-map');}catch(_){}}this.byId('openMapPanel').classList.add('hidden');});
    this.byId('mapRenderMode').addEventListener('change',()=>window.TulayNavigation.setMode(this.byId('mapRenderMode').value));
    this.byId('refreshMapCatalog').addEventListener('click',()=>this.attempt(async()=>{await this.refreshCatalog();await this.refreshWorkspace();}));
    this.byId('refreshWaypoints').addEventListener('click',()=>this.attempt(()=>this.refreshWorkspace()));
    this.byId('managedMapSelect').addEventListener('change',()=>this.attempt(()=>this.open(this.byId('managedMapSelect').value)));
    this.byId('viewManagedOnDrive').addEventListener('click',()=>this.showOnDrive());
    this.byId('taskReturnToMap').addEventListener('click',event=>{
      event.preventDefault();
      if(window.TulayConsole?.view==='drive'){
        if(window.TulayConsole.hideViewerPanel?.('driveTaskSlot'))this.byId('driveMapWorkspace').scrollIntoView({block:'nearest'});
      }else this.showOnDrive();
    });
    this.byId('fitManagedMap').addEventListener('click',()=>this.fit());
    this.byId('mapEditTool').addEventListener('change',()=>{this.picking=false;this.pendingPoint=null;this.refreshControls();this.draw();});
    this.byId('undoMapStroke').addEventListener('click',()=>{this.strokes.pop();this.draw();});
    this.byId('commitMapEdits').addEventListener('click',()=>this.attempt(async()=>{
      if(!this.map || !this.strokes.length)throw new Error('请先使用画笔编辑地图');
      const value=await api('/api/v1/maps/'+this.map.id+'/edits',{expected_revision:this.map.revision,strokes:this.strokes});
      this.strokes=[];await this.refreshCatalog();await this.open(value.map.id,value.map.revision);toast('地图已保存为新版本');
    }));
    this.byId('renameManagedMap').addEventListener('click',()=>this.attempt(async()=>{
      if(!this.map)throw new Error('请先打开地图');
      const value=await api('/api/v1/maps/'+this.map.id+'/rename',{name:this.byId('managedMapName').value});
      this.map.name=value.map.name;this.byId('managedMapTitle').textContent=this.map.name;await this.refreshCatalog();this.refreshControls();
    }));
    this.byId('newWaypoint').addEventListener('click',()=>this.newPoint());
    this.byId('waypointHeadingMode').addEventListener('change',()=>this.updatePointHeading());
    this.byId('addCurrentWaypoint').addEventListener('click',()=>this.attempt(()=>this.addCurrentPoint()));
    this.byId('deleteManagedMap').addEventListener('click',()=>this.attempt(()=>this.deleteCurrentMap()));
    this.byId('refreshMapRecycle').addEventListener('click',()=>this.attempt(()=>this.refreshRecycle()));
    this.byId('mapRecyclePanel').addEventListener('toggle',()=>{if(this.byId('mapRecyclePanel').open)this.attempt(()=>this.refreshRecycle());});
    this.byId('waypointForm').addEventListener('submit',event=>{event.preventDefault();this.attempt(()=>this.savePoint());});
    this.byId('addWaypointToTask').addEventListener('click',()=>this.attempt(()=>this.addFormPoint()));
    this.byId('newMapTask').addEventListener('click',()=>{if(this.locked())return;this.newTask();});
    this.byId('mapTaskForm').addEventListener('submit',event=>{event.preventDefault();this.attempt(()=>this.saveTask());});
    for(const id of ['mapTaskName','mapTaskLoops'])this.byId(id).addEventListener('input',()=>{this.taskDirty=true;this.refreshControls();});
    this.canvas.addEventListener('pointerdown',event=>{
      if(!this.map || event.button!==0)return;this.canvas.setPointerCapture(event.pointerId);
      this.drag={x:event.clientX,y:event.clientY,startX:event.clientX,startY:event.clientY};this.editAt(event);
    });
    this.canvas.addEventListener('pointermove',event=>{
      if(!this.drag)return;
      const tool=this.byId('mapEditTool').value;
      if(tool==='pan'){this.camera.x-=(event.clientX-this.drag.x)/this.camera.scale;this.camera.y+=(event.clientY-this.drag.y)/this.camera.scale;}
      else if(tool!=='point')this.editAt(event);
      this.drag.x=event.clientX;this.drag.y=event.clientY;this.draw();
    });
    this.canvas.addEventListener('pointerup',event=>{
      const drag=this.drag;this.drag=null;
      if(drag && this.byId('mapEditTool').value==='pan' && Math.hypot(event.clientX-drag.startX,event.clientY-drag.startY)<5){
        const b=this.canvas.getBoundingClientRect(),p=this.world(event.clientX-b.left,event.clientY-b.top);this.selectAt(p,this.camera.scale);
      }
    });this.canvas.addEventListener('pointercancel',()=>{this.drag=null;});
    this.canvas.addEventListener('wheel',event=>{event.preventDefault();this.camera.scale=Math.max(2,Math.min(800,this.camera.scale*Math.exp(-event.deltaY*.001)));this.draw();},{passive:false});
    this.newTask();
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)this.attempt(()=>this.refreshWorkspace({quiet:true}));});
    this.syncTimer=setInterval(()=>{if(!document.hidden && typeof authenticated!=='undefined' && authenticated && this.map)this.attempt(()=>this.refreshWorkspace({quiet:true}));},5000);
  },
  applyDriveSource(){window.TulayNavigation.activate();this.attempt(()=>this.restoreWorkspace());setTimeout(()=>resizeMap(),0);},
  async restoreWorkspace(activeMap=null){
    if(this.map || this.restorePromise)return this.restorePromise;
    if(activeMap && performance.now()<(this.restoreRetryAt || 0))return;
    let last;try{last=JSON.parse(localStorage.getItem('tulay-last-task-map') || 'null');}catch(_){}
    const candidate=activeMap?{id:activeMap.map_id,revision:activeMap.map_revision}:null;
    const valid=map=>Boolean(map && /^[a-f0-9]{32}$/.test(map.id) && Number.isInteger(map.revision));
    const preferred=valid(last)?last:candidate;
    if(!valid(preferred))return;
    // A failed restore must not prevent retrying the robot's current map.
    this.restorePromise=(async()=>{
      try{
        return await this.open(preferred.id,preferred.revision,true);
      }catch(error){
        if(error.status===404 && valid(candidate) && this.key(preferred)!==this.key(candidate)){
          return this.open(candidate.id,candidate.revision,true);
        }
        if(error.status===404 && preferred===last){
          try{localStorage.removeItem('tulay-last-task-map');}catch(_){}
        }
        throw error;
      }
    })().catch(error=>{
      this.restoreRetryAt=performance.now()+5000;
      if(!activeMap)toast('上次地图无法恢复：'+error.message);
    })
      .finally(()=>{this.restorePromise=null;});
    return this.restorePromise;
  },
  draftKey(){return 'tulay-navigation-draft:'+this.key();},
  rememberDraft(){
    if(!this.map || this.restoring)return;
    const key=this.draftKey(),text=JSON.stringify({taskId:this.taskId,steps:this.steps,options:this.steps.map((id,i)=>this.arrivalOptions(i)),name:this.byId('mapTaskName').value,loops:this.byId('mapTaskLoops').value,dirty:this.taskDirty});
    if(key===this.lastDraftKey && text===this.lastDraftText)return;
    try{localStorage.setItem(key,text);this.lastDraftKey=key;this.lastDraftText=text;}
    catch(_){if(!this.storageWarning){this.storageWarning=true;toast('浏览器无法保存任务草稿，请及时保存任务；已保存点位不受影响');}}
  },
  restoreDraft(){
    let draft;try{draft=JSON.parse(localStorage.getItem(this.draftKey()) || 'null');}catch(_){return;}
    if(!draft || !Array.isArray(draft.steps) || draft.steps.length>20 || typeof draft.name!=='string')return;
    const kept=draft.steps.map((id,i)=>({id,option:draft.options?.[i]})).filter(v=>this.points.some(p=>p.id===v.id));
    this.steps=kept.map(v=>v.id);this.stepOptions=kept.map(v=>({wait_s:Number.isFinite(v.option?.wait_s)?Math.max(0,Math.min(3600,v.option.wait_s)):0,require_continue:v.option?.require_continue===true}));
    this.taskId=this.tasks.some(t=>t.id===draft.taskId)?draft.taskId:null;this.taskDirty=Boolean(draft.dirty || kept.length!==draft.steps.length || (draft.taskId && !this.taskId));
    this.byId('mapTaskName').value=draft.name.slice(0,80);this.byId('mapTaskLoops').value=/^(?:[0-9]|1[0-9]|20)$/.test(String(draft.loops))?draft.loops:'1';
    if(this.taskId && draft.dirty===false)this.applyTask(this.tasks.find(t=>t.id===this.taskId));
    if(kept.length!==draft.steps.length)toast('任务草稿中已移除的点位已清理，请检查并重新保存任务');
  },
  async refreshWorkspace({quiet=false}={}){
    if(!this.map || this.pointWrites || this.savePromise || this.syncBusy)return;
    const key=this.key(),serial=this.openSerial,mutation=this.workspaceMutation;this.syncBusy=true;
    try{
      const [p,t]=await Promise.all([api('/api/v1/maps/'+this.map.id+'/waypoints',null,{priority:'low'}),api('/api/v1/maps/'+this.map.id+'/tasks',null,{priority:'low'})]);
      if(key!==this.key() || serial!==this.openSerial || mutation!==this.workspaceMutation || this.pointWrites || this.savePromise)return;
      const changed=JSON.stringify(this.points)!==JSON.stringify(p.waypoints) || JSON.stringify(this.tasks)!==JSON.stringify(t.tasks);
      let draftChanged=false;
      this.points=p.waypoints;this.tasks=t.tasks;
      if(this.taskId && !this.taskDirty && !this.editingBlocked()){
        const task=this.tasks.find(t=>t.id===this.taskId);
        if(!task){this.taskId=null;this.taskDirty=true;draftChanged=true;}
        else {
          const serverSteps=task.waypoint_ids.map((id,i)=>({
            wait_s:task.steps?.[i]?.wait_s ?? 0,require_continue:task.steps?.[i]?.require_continue ?? false
          }));
          if(JSON.stringify(this.steps)!==JSON.stringify(task.waypoint_ids) ||
             JSON.stringify(this.steps.map((_,i)=>this.arrivalOptions(i)))!==JSON.stringify(serverSteps) ||
             this.byId('mapTaskName').value!==task.name || Number(this.byId('mapTaskLoops').value)!==task.loops){
            this.applyTask(task);draftChanged=true;
          }
        }
      }
      if(changed || draftChanged){this.paintPoints();this.paintTasks();this.paintSteps();this.draw();window.TulayDriveMap?.draw();}
      if(!quiet){this.newPoint();toast('点位库与任务列表已刷新，可重新选择并编辑');}
    }catch(error){if(!quiet)throw error;}finally{this.syncBusy=false;}
  },
  activate(){this.active=true;this.fitOnResize=true;if(this.picking)this.byId('mapEditTool').value='point';this.resize();this.attempt(async()=>{await this.refreshCatalog();if(!this.map && this.maps.length)await this.open(this.maps[0].id);});},
  deactivate(){this.active=false;},
  showOnDrive(){
    if(!this.map){toast('请先打开保存地图');return;}
    if(window.TulayNavigation.selectSaved(this.map)){window.TulayConsole.show('drive');setTimeout(()=>this.byId('mapContainer').scrollIntoView?.({block:'start',behavior:'smooth'}),0);}
  },
  canChangeMap(next){
    if(this.key(next)===this.key())return true;
    if(this.locked()){toast('请先取消当前导航任务再切换地图');return false;}
    return !(this.taskDirty || this.strokes.length) || window.confirm('当前任务或地图有未保存编辑，是否放弃并切换地图？');
  },
  attachDriveMap(map){
    if(map && this.key(map)!==this.key())this.attempt(()=>this.open(map.id,map.revision,true));
    this.refreshControls();
  },
  async refreshCatalog(){
    const [value,ros]=await Promise.all([api('/api/v1/maps'),api('/api/v1/maps/importable')]);this.maps=value.maps || [];
    const rosSelect=this.byId('rosMapSelect'),previousRos=rosSelect.value;rosSelect.replaceChildren();
    const rosEmpty=document.createElement('option');rosEmpty.value='';rosEmpty.textContent=ros.maps?.length?'请选择 ROS 地图':'目录中暂无 ROS 地图';rosSelect.append(rosEmpty);
    for(const filename of ros.maps || []){const option=document.createElement('option');option.value=filename;option.textContent=filename;rosSelect.append(option);}
    rosSelect.value=(ros.maps || []).includes(previousRos)?previousRos:'';
    for(const id of ['managedMapSelect','driveMapSelect']){
      const select=this.byId(id),previous=select.value;select.replaceChildren();const empty=document.createElement('option');empty.value='';empty.textContent=this.maps.length?'请选择保存地图':'暂无保存地图';select.append(empty);
      for(const map of this.maps){const option=document.createElement('option');option.value=map.id;const repeated=this.maps.filter(other=>this.nameKey(other.name)===this.nameKey(map.name)).length>1;option.textContent=map.name+' · v'+map.revision+(repeated?' · '+map.id.slice(0,6):'');select.append(option);}
      select.value=this.maps.some(map=>map.id===previous)?previous:'';
    }
    if(this.map)this.byId('managedMapSelect').value=this.map.id;
  },
  async openSaveDialog(preferred=null){
    const navigation=window.TulayNavigation,gateway=navigation.liveValue?.gateway || window.TulayH7?.gateway;
    let capture=this.pendingCapture;
    if(gateway?.managed_processes?.mapping && !(preferred==='capture' && capture)){
      capture=(await api('/api/v1/mapping/capture',{})).capture;this.pendingCapture=capture;preferred='capture';
    }else if(!capture){
      capture=(await api('/api/v1/mapping/captures/latest')).capture;
    }
    this.saveSources={};const select=this.byId('saveMapSource');select.replaceChildren();
    const add=(key,label,value)=>{this.saveSources[key]=value;const option=document.createElement('option');option.value=key;option.textContent=label;select.append(option);};
    if(capture)add('capture',(this.pendingCapture?.id===capture.id?'本次建图结果':'待保存建图快照')+' · '+new Date(capture.captured_at_s*1000).toLocaleString(),{capture,meta:capture.map});
    if(navigation.savedMap)add('saved','已打开地图副本 · '+navigation.savedMap.name,{map:navigation.savedMap,meta:navigation.savedMap});
    if(navigation.liveValue?.map && !gateway?.managed_processes?.mapping)add('live','当前实时地图快照',{meta:navigation.liveValue.map});
    if(!Object.keys(this.saveSources).length)throw new Error('暂无可保存地图；请先完成一次建图');
    select.value=this.saveSources[preferred]?preferred:this.pendingCapture && this.saveSources.capture?'capture':this.saveSources.saved?'saved':Object.keys(this.saveSources)[0];
    this.paintSaveSource();this.byId('saveMapPanel').classList.remove('hidden');
  },
  paintSaveSource(){
    const source=this.saveSources?.[this.byId('saveMapSource').value];
    this.byId('saveMapSourceHint').textContent=source?(source.capture?'此快照已固定，停止建图后或刷新页面仍可保存。':source.map?'保存当前已打开地图的独立副本。':'保存当前实时地图，保存时固定完整快照。')+' '+source.meta.width+' × '+source.meta.height+' 栅格；文件保存到主控板地图目录。':'';
  },
  async saveCurrent(){
    let source=this.saveSources?.[this.byId('saveMapSource').value];
    if(!source)throw new Error('请先选择保存来源');
    if(!source.map && !source.capture){source={capture:(await api('/api/v1/mapping/capture',{})).capture};source.meta=source.capture.map;}
    const meta=source.meta;
    if(!meta)throw new Error('尚无可保存地图');
    const request={name:this.byId('saveMapName').value,source_version:meta.version,request_id:'map_'+this.id()};
    if(source.map)request.source_map_id=source.map.id;
    if(source.capture)request.source_capture_id=source.capture.id;
    const value=await api('/api/v1/maps',request);if(source.capture?.id===this.pendingCapture?.id)this.pendingCapture=null;this.byId('saveMapPanel').classList.add('hidden');await this.refreshCatalog();
    this.byId('driveMapSelect').value=value.map.id;toast('地图已保存');
  },
  async open(identity,revision=null,approved=false){
    if(!identity)return;
    if(this.map?.id===identity && (revision===null || this.map.revision===revision)){await this.refreshWorkspace();this.refreshControls();return this.map;}
    const next={id:identity,revision};if(!approved && !this.canChangeMap(next))return null;
    const serial=(this.openSerial || 0)+1;this.openSerial=serial;
    const query=revision===null?'':'?revision='+revision;
    const [m,p,t]=await Promise.all([api('/api/v1/maps/'+identity+query),api('/api/v1/maps/'+identity+'/waypoints'),api('/api/v1/maps/'+identity+'/tasks')]);
    if(serial!==this.openSerial)return null;
    this.restoring=true;this.map=m.map;this.image=null;this.points=p.waypoints;this.tasks=t.tasks;this.strokes=[];this.pendingPoint=null;this.picking=false;this.taskDirty=false;this.newPoint();this.newTask();this.restoreDraft();this.restoring=false;
    try{localStorage.setItem('tulay-last-task-map',JSON.stringify({id:this.map.id,revision:this.map.revision}));}catch(_){}
    this.byId('managerMapEmpty').textContent='地图图像读取中';this.byId('managerMapEmpty').classList.remove('hidden');
    this.byId('managedMapTitle').textContent=this.map.name;this.byId('managedMapName').value=this.map.name;
    this.byId('managedMapMeta').textContent='版本 '+this.map.revision+' · '+this.map.width+' × '+this.map.height+' · '+this.map.resolution_m.toFixed(3)+' m/格';
    this.byId('managedMapExport').href='/api/v1/maps/'+identity+'/export';this.byId('managedMapSelect').value=identity;
    const key=this.key();this.loadingKey=key;const image=new Image();
    image.onload=()=>{if(this.loadingKey!==key)return;this.image=image;this.byId('managerMapEmpty').classList.add('hidden');this.fit();};
    image.onerror=()=>{if(this.loadingKey===key)toast('地图图像读取失败');};image.src=this.map.image_url;
    this.paintPoints();this.paintTasks();this.paintSteps();this.draw();
    if(this.key(window.TulayNavigation?.savedMap)!==key)window.TulayNavigation.selectSaved(this.map);
    return this.map;
  },
  updatePointHeading(){const fixed=this.byId('waypointHeadingMode').value==='fixed';this.byId('waypointYaw').disabled=!fixed;this.byId('waypointYaw').required=fixed;},
  newPoint(){this.pointId=null;this.pointEditToken=null;this.pendingPoint=null;for(const id of ['waypointName','waypointX','waypointY'])this.byId(id).value='';this.byId('waypointYaw').value='0';this.byId('waypointHeadingMode').value='none';this.updatePointHeading();this.byId('waypointKind').value='navigation';this.byId('waypointEditStatus').textContent='新点位 · 保存后可跨客户端使用';this.draw();},
  newPointYaw(current=null){
    const mode=this.byId('goalHeadingMode').value;if(mode==='none')return null;
    if(mode==='fixed'){
      const text=this.byId('goalYaw').value.trim(),degrees=Number(text);
      if(!text || !Number.isFinite(degrees) || Math.abs(degrees)>180)throw new Error('请填写 -180 至 180 度');return degrees*Math.PI/180;
    }
    const pose=current || window.TulayDriveMap?.view?.().currentPose?.() || window.TulayNavigation?.value?.pose;
    const yaw=pose?.yaw ?? pose?.yaw_rad;if(!Number.isFinite(yaw))throw new Error('当前车头朝向不可用，可选择“不指定角度”');return yaw;
  },
  addCurrentPoint(){
    const view=window.TulayDriveMap?.view?.(),pose=view?.currentPose?.();
    if(!view?.fresh || !window.TulayNavigation?.canOverlay?.() || !pose || ![pose.x,pose.y].every(Number.isFinite))throw new Error('请先完成地图定位或手动显示对齐，并等待新鲜里程计');
    return this.addDrivePoint({x_m:pose.x,y_m:pose.y,yaw_rad:this.newPointYaw(pose)});
  },
  pointFromForm(){
    if(!this.editable())throw new Error('请先打开当前版本地图，任务执行时不能编辑');
    const fixed=this.byId('waypointHeadingMode').value==='fixed';
    const fields=(fixed?['waypointX','waypointY','waypointYaw']:['waypointX','waypointY']).map(id=>this.byId(id).value.trim());
    if(fields.some(value=>value==='') || fields.some(value=>!Number.isFinite(Number(value))))throw new Error('请填写有效的 X、Y 和朝向');
    const [x,y,degrees]=fields.map(Number);if(fixed && (degrees < -180 || degrees > 180))throw new Error('朝向需在 -180 至 180 度');
    if(!this.inside({x,y}))throw new Error('点位超出地图范围');
    return {id:this.pointId || this.id(),name:this.byId('waypointName').value.trim(),x,y,yaw:fixed?degrees*Math.PI/180:null,kind:this.byId('waypointKind').value};
  },
  selectPoint(identity,index=null){
    const point=this.points.find(p=>p.id===identity);if(!point)return;
    this.pointId=identity;this.pointEditToken=point.edit_token;if(index!==null)this.selectedStep=index;else this.selectedStep=this.steps.indexOf(identity);
    this.byId('waypointEditStatus').textContent='编辑 '+point.name+' · '+identity.slice(0,6)+' · 修改后点击保存点位';
    this.byId('waypointName').value=point.name;this.byId('waypointX').value=Number(point.x.toFixed(3));this.byId('waypointY').value=Number(point.y.toFixed(3));
    this.byId('waypointYaw').value=point.yaw===null?'':Number((point.yaw*180/Math.PI).toFixed(1));this.byId('waypointKind').value=point.kind;
    this.byId('waypointHeadingMode').value=point.yaw===null?'none':'fixed';this.updatePointHeading();
    this.pendingPoint={x:point.x,y:point.y};
    if(this.mapOnDrive())window.TulayH7?.chooseGoal({x_m:point.x,y_m:point.y,yaw_rad:point.yaw});
    this.paintSteps();this.draw();window.TulayDriveMap?.draw();
  },
  upsertPoint(point){const index=this.points.findIndex(p=>p.id===point.id);if(index<0)this.points.push(point);else this.points[index]=point;},
  pointLabel(point){return point.name+((this.pointNameCounts?.get(this.nameKey(point.name)) || 0)>1?' · '+point.id.slice(0,6)+'（原有重名）':'');},
  selectAt(p,scale){
    if(!this.map || !Number.isFinite(scale) || scale<=0)return false;
    const hit=this.points.map(point=>({point,d:Math.hypot(point.x-p.x,point.y-p.y)*scale})).filter(v=>v.d<=14).sort((a,b)=>a.d-b.d)[0];
    if(!hit)return false;
    this.selectPoint(hit.point.id);
    if(window.TulayConsole?.view==='drive')window.TulayConsole.showViewerPanel?.('driveTaskSlot');
    else this.byId('taskPanel').scrollIntoView?.({block:'nearest',behavior:'smooth'});
    return true;
  },
  enqueuePoint(action){
    this.workspaceMutation=(this.workspaceMutation || 0)+1;
    this.pointWrites=(this.pointWrites || 0)+1;this.refreshControls();
    const pending=(this.pointQueue || Promise.resolve()).catch(()=>{}).then(action);
    const done=pending.finally(()=>{this.pointWrites--;this.refreshControls();});this.pointQueue=done;return done;
  },
  async writePoint(point,{automatic=false,createOnly=false,token=null}={}){
    const key=this.key(),request={id:point.id,map_id:this.map.id,map_revision:this.map.revision,name:point.name,auto_name:automatic,create_only:createOnly,expected_edit_token:token,x_m:point.x,y_m:point.y,yaw_rad:point.yaw,kind:point.kind};
    let result;try{result=await api('/api/v1/waypoints',request);}catch(error){if(error.status)throw error;result=await api('/api/v1/waypoints',request);}
    if(this.key()!==key)throw new Error('点位已保存，但地图已切换，请重新打开原地图查看');
    this.upsertPoint(result.waypoint);this.paintPoints();return result.waypoint;
  },
  addFormPoint(){
    if(this.steps.length>=20)throw new Error('一条任务最多20个点');const point=this.pointFromForm(),token=this.pointEditToken,createOnly=!this.pointId;
    return this.enqueuePoint(async()=>{if(this.steps.length>=20)throw new Error('一条任务最多20个点');const saved=await this.writePoint(point,{automatic:!point.name,createOnly,token});this.appendStep(saved.id);});
  },
  addDrivePoint(pose){
    if(this.steps.length>=20)throw new Error('一条任务最多20个点');
    if(!this.editable() || !this.mapOnDrive())throw new Error('请先打开保存地图再添加导航点');
    if(!this.inside({x:pose.x_m,y:pose.y_m}))throw new Error('点位超出地图范围');
    if(pose.yaw_rad!==null && !Number.isFinite(pose.yaw_rad))throw new Error('请选择有效的导航点朝向');
    const point={id:this.id(),name:'',x:Number(pose.x_m.toFixed(3)),y:Number(pose.y_m.toFixed(3)),yaw:pose.yaw_rad,kind:'navigation'};
    return this.enqueuePoint(async()=>{if(this.steps.length>=20)throw new Error('一条任务最多20个点');const saved=await this.writePoint(point,{automatic:true,createOnly:true});this.appendStep(saved.id);});
  },
  appendStep(identity){
    if(!this.editable())throw new Error('当前不能编辑导航任务');if(this.steps.length>=20)throw new Error('一条任务最多20个点');
    this.steps.push(identity);this.stepOptions.push({wait_s:0,require_continue:false});this.selectedStep=this.steps.length-1;this.taskDirty=true;
    if(!this.byId('mapTaskName').value.trim()){
      let name='导航任务',number=2;while(this.tasks.some(task=>this.nameKey(task.name)===this.nameKey(name)))name='导航任务 '+number++;
      this.byId('mapTaskName').value=name;
    }
    this.selectPoint(identity,this.selectedStep);toast('点位已保存，已加入第 '+this.steps.length+' 步；任务请另行保存');
  },
  savePoint(){
    if(this.pointWrites)throw new Error('正在保存点位，请稍候');const point=this.pointFromForm(),token=this.pointEditToken,createOnly=!this.pointId;
    return this.enqueuePoint(async()=>{const saved=await this.writePoint(point,{automatic:!point.name,createOnly,token});this.selectPoint(saved.id);this.paintSteps();toast('导航点已保存，两处地图已同步');});
  },
  paintPoints(){
    this.pointNameCounts=new Map();for(const point of this.points){const key=this.nameKey(point.name);this.pointNameCounts.set(key,(this.pointNameCounts.get(key) || 0)+1);}
    const list=this.byId('waypointList');list.replaceChildren();
    if(!this.points.length){list.textContent='暂无点位，可在任意地图视图中添加。';return;}
    for(const point of this.points){const row=document.createElement('div');row.className='manager-list-row';
      row.append(this.button(this.pointLabel(point),()=>this.selectPoint(point.id)),
        this.button('加入任务',()=>this.appendStep(point.id)),this.button('移除',async()=>{
          if(this.locked())throw new Error('任务执行中不能移除点位');
          if(!point._draft)await api('/api/v1/waypoints/'+point.id+'/archive',{map_id:this.map.id});
          this.points=this.points.filter(p=>p.id!==point.id);const kept=this.steps.map((id,i)=>({id,options:this.arrivalOptions(i)})).filter(v=>v.id!==point.id);this.steps=kept.map(v=>v.id);this.stepOptions=kept.map(v=>v.options);this.taskDirty=true;
          this.paintPoints();this.paintSteps();this.draw();
        }));list.append(row);
    }
  },
  newTask(){
    this.taskId=null;this.steps=[];this.stepOptions=[];this.selectedStep=0;this.taskDirty=false;this.picking=false;this.points=this.points.filter(point=>!point._draft);
    this.byId('mapTaskName').value='';this.byId('mapTaskLoops').value='1';this.paintSteps();this.paintTasks();this.draw();window.TulayDriveMap?.draw();
  },
  setPicking(value){
    if(value && (!this.editable() || !this.mapOnDrive())){toast('请先打开保存地图');return;}
    this.picking=Boolean(value);if(this.active && value)this.byId('mapEditTool').value='point';
    if(value){window.TulayDriveMap?.cancelManualPointSelection?.();if(window.TulayNavigation)window.TulayNavigation.pickingAlignment=false;if(window.TulayH7)window.TulayH7.pickingInitial=false;}
    this.refreshControls();this.byId('map').classList.toggle('select-goal',this.picking);
    toast(this.picking?'点击地图按顺序添加导航点，尚不运动':'已结束地图加点');
  },
  undoStep(){if(this.locked())return;this.steps.pop();this.stepOptions.pop();this.selectedStep=Math.max(0,this.steps.length-1);this.taskDirty=true;this.paintSteps();this.draw();window.TulayDriveMap?.draw();},
  clearSteps(){if(this.locked())return;this.steps=[];this.stepOptions=[];this.selectedStep=0;this.taskDirty=true;this.paintSteps();this.draw();window.TulayDriveMap?.draw();},
  refreshControls(){
    this.rememberDraft();
    const editable=this.editable(),count=this.steps.length,live=window.TulayNavigation?.liveValue?.gateway;
    this.byId('taskMapBadge').textContent=this.map?this.map.name+' · v'+this.map.revision:'未选择地图';
    this.byId('routeSummary').textContent=this.map?(count+' 个步骤 · '+(this.pointWrites?'正在保存点位…':this.taskDirty?'任务草稿已暂存本机 · 请保存任务':this.taskId?'任务已保存':'新任务')):'打开保存地图后，在地图上添加导航点。';
    for(const id of ['mapGoalToggle','editRoute']){const button=this.byId(id);button.disabled=!editable || !this.mapOnDrive();button.textContent=this.picking?'加点中 · 点击结束':'地图加点';button.setAttribute('aria-pressed',String(this.picking));}
    this.byId('snapGrid').disabled=!editable;this.byId('undoRoute').disabled=!editable || !count;this.byId('clearRoute').disabled=!editable || !count;
    this.byId('addCurrentWaypoint').disabled=!editable || !this.mapOnDrive();
    this.byId('deleteManagedMap').disabled=!editable || live?.active_map?.map_id===this.map?.id;
    this.byId('saveNavigationTask').disabled=!editable || !count;this.byId('mapTaskLoops').disabled=this.locked();this.byId('mapTaskName').disabled=this.locked();
    for(const input of this.byId('mapTaskSteps').querySelectorAll?.('input') || [])input.disabled=this.locked();
    this.byId('executeNavGoal').disabled=!count || this.locked() || !this.mapOnDrive();
    this.byId('executeNavGoal').textContent=!live?.readiness?.can_send_goal?'查看导航准备':this.taskDirty || !this.taskId?'保存并执行任务':'执行导航任务';
    this.byId('navigationPreparationHint').textContent=live?.readiness?.can_send_goal?'导航已就绪 · 按地图障碍物规划绕行':window.TulayNavigation?.liveValue?.mapping?.engine==='cartographer'?'当前 Cartographer 正在建图；使用旧地图导航需结束建图后加载地图定位。':'准备顺序：加载地图 → 设置并确认位姿 → 启动 Nav2 → 执行任务';
  },
  arrivalOptions(index){
    this.stepOptions ||= [];return this.stepOptions[index] ||= {wait_s:0,require_continue:false};
  },
  swapSteps(a,b){
    const first=this.arrivalOptions(a),second=this.arrivalOptions(b);
    [this.steps[a],this.steps[b]]=[this.steps[b],this.steps[a]];
    [this.stepOptions[a],this.stepOptions[b]]=[second,first];
  },
  arrivalFields(index){
    const settings=this.arrivalOptions(index),box=document.createElement('div');box.className='task-arrival-options';
    const label=document.createElement('label'),caption=document.createElement('span'),wait=document.createElement('input');
    caption.textContent='停留 / 秒';wait.type='number';wait.min='0';wait.max='3600';wait.step='0.5';wait.value=settings.wait_s;wait.setAttribute('aria-label','第'+(index+1)+'点停留秒数');label.append(caption,wait);
    const manualLabel=document.createElement('label'),manual=document.createElement('input'),manualText=document.createElement('span');
    manual.type='checkbox';manual.checked=settings.require_continue;manualText.textContent='人工继续';manualLabel.append(manual,manualText);
    const change=()=>{
      if(this.locked())return;
      const text=wait.value.trim(),seconds=Number(text);
      if(!text || !Number.isFinite(seconds) || seconds<0 || seconds>3600){wait.value=settings.wait_s;toast('停留时间需为0～3600秒');return;}
      settings.wait_s=seconds;settings.require_continue=manual.checked;this.taskDirty=true;this.refreshControls();
    };
    wait.addEventListener('change',change);manual.addEventListener('change',change);
    wait.disabled=manual.disabled=this.locked();box.append(label,manualLabel);return box;
  },
  paintSteps(){
    const list=this.byId('mapTaskSteps');list.replaceChildren();this.refreshControls();
    if(!this.steps.length){
      const navigation=window.TulayH7;
      if(navigation){navigation.goal=null;navigation.path=null;this.byId('h7GoalLabel').textContent='当前点：尚未选择';navigation.update(navigation.gateway || window.TulayNavigation?.liveValue?.gateway);}
      list.textContent='点击“地图加点”，或从点位库加入导航点。';window.TulayDriveMap?.draw();return;
    }
    this.steps.forEach((identity,index)=>{const point=this.points.find(p=>p.id===identity),row=document.createElement('div');row.className='manager-step'+(index===this.selectedStep?' selected':'');
      const select=this.button('',()=>this.selectPoint(identity,index));select.className='step-select';const name=document.createElement('b'),position=document.createElement('span');
      name.textContent=(index+1)+'. '+(point?.name || '点位已移除');position.className='step-position';position.textContent=point?point.x.toFixed(2)+', '+point.y.toFixed(2)+' m · '+(point.yaw===null?'不指定朝向':(point.yaw*180/Math.PI).toFixed(0)+'°'):'';select.append(name,position);
      row.append(select,this.button('↑',()=>{if(this.locked())return;if(index>0)this.swapSteps(index-1,index);this.taskDirty=true;this.selectedStep=Math.max(0,index-1);this.paintSteps();this.draw();window.TulayDriveMap?.draw();}),
        this.button('↓',()=>{if(this.locked())return;if(index<this.steps.length-1)this.swapSteps(index+1,index);this.taskDirty=true;this.selectedStep=Math.min(this.steps.length-1,index+1);this.paintSteps();this.draw();window.TulayDriveMap?.draw();}),
        this.button('移除',()=>{if(this.locked())return;this.steps.splice(index,1);this.stepOptions.splice(index,1);this.taskDirty=true;this.selectedStep=Math.min(this.selectedStep,this.steps.length-1);this.paintSteps();this.draw();window.TulayDriveMap?.draw();}));row.append(this.arrivalFields(index));list.append(row);
    });
    window.TulayDriveMap?.draw();
  },
  saveTask(){
    if(this.pointWrites)throw new Error('点位正在保存，请稍候再保存任务');
    if(this.savePromise)return this.savePromise;
    this.savePromise=this.persistTask().finally(()=>{this.savePromise=null;this.refreshControls();});this.refreshControls();return this.savePromise;
  },
  async persistTask(){
    if(!this.editable() || !this.steps.length)throw new Error('请先选择地图并添加导航点');
    const text=this.byId('mapTaskLoops').value.trim(),loops=Number(text),name=this.byId('mapTaskName').value.trim();
    if(!name)throw new Error('请输入任务名称');if(!text || !Number.isInteger(loops) || loops<0 || loops>20)throw new Error('循环次数需为 0 至 20，0 为持续循环');
    if(this.tasks.some(task=>task.id!==this.taskId && this.nameKey(task.name)===this.nameKey(name)))throw new Error('本地图的任务名称已存在，请使用其他名称');
    const key=this.key(),points=this.steps.map(identity=>this.points.find(point=>point.id===identity));
    if(points.some(point=>!point || (point.yaw!==null && !Number.isFinite(point.yaw))))throw new Error('导航点或朝向无效');
    for(const point of points){if(!point._draft)continue;
      const value=await api('/api/v1/waypoints',{id:point.id,map_id:this.map.id,map_revision:this.map.revision,name:point.name,x_m:point.x,y_m:point.y,yaw_rad:point.yaw,kind:point.kind});
      if(this.key()!==key)throw new Error('地图已切换，请重新检查任务');this.upsertPoint(value.waypoint);
    }
    const value={map_id:this.map.id,map_revision:this.map.revision,name,waypoint_ids:[...this.steps],steps:this.steps.map((identity,i)=>({...this.arrivalOptions(i),waypoint_id:identity})),loops};if(this.taskId)value.id=this.taskId;
    const result=await api('/api/v1/tasks',value);if(this.key()!==key)throw new Error('地图已切换，请重新检查任务');
    this.taskId=result.task_id;this.taskDirty=false;this.tasks=(await api('/api/v1/maps/'+this.map.id+'/tasks')).tasks;this.paintPoints();this.paintTasks();this.paintSteps();toast('导航任务已保存');return this.taskId;
  },
  async executeCurrent(){
    if(this.pointWrites)throw new Error('点位正在保存，请稍候再执行任务');
    if(!this.map || !this.steps.length)throw new Error('请先添加导航任务点');
    let state;
    try{({state}=await window.TulayH7.current(this.map));if(!state.readiness?.can_send_goal)throw new Error(state.readiness?.reasons?.join('；') || '导航尚未就绪');}
    catch(error){window.TulayH7.showPreparation?.(error.message);throw error;}
    if(this.taskDirty || !this.taskId)await this.saveTask();
    await window.TulayH7.executeTask(this.map,this.taskId);
  },
  applyTask(task){
    this.taskId=task.id;this.steps=[...task.waypoint_ids];this.stepOptions=this.steps.map((id,i)=>({wait_s:task.steps?.[i]?.wait_s ?? 0,require_continue:task.steps?.[i]?.require_continue ?? false}));this.selectedStep=0;this.taskDirty=false;this.picking=false;
    this.byId('mapTaskName').value=task.name;this.byId('mapTaskLoops').value=task.loops;
  },
  paintTasks(){
    const list=this.byId('mapTaskList');list.replaceChildren();if(!this.tasks.length){list.textContent='暂无已保存任务';return;}
    for(const task of this.tasks){const row=document.createElement('div');row.className='task-list-row';const button=this.button(task.name+(task.review_reason==='missing_waypoints'?' · 缺少点位':task.needs_review?' · 地图坐标已变更':''),()=>{
      if(this.locked())throw new Error('任务执行中不能切换任务');
      if(this.taskDirty && !window.confirm('是否放弃当前任务的未保存更改？'))return;
      this.applyTask(task);this.paintSteps();this.paintTasks();this.draw();
      if(this.steps.length)this.selectPoint(this.steps[0],0);
    });button.classList.toggle('selected',task.id===this.taskId);row.append(button,this.button('删除',()=>this.deleteTask(task)));list.append(row);}
  },
  async deleteTask(task){
    if(this.locked())throw new Error('请先结束当前任务');if(!window.confirm('删除任务“'+task.name+'”？将移入回收站，可恢复。'))return;
    await api('/api/v1/tasks/'+task.id+'/archive',{map_id:this.map.id});
    if(this.taskId===task.id)this.newTask();this.tasks=(await api('/api/v1/maps/'+this.map.id+'/tasks')).tasks;this.paintTasks();toast('任务已移入回收站');
  },
  async deleteCurrentMap(){
    if(!this.map || this.locked() || window.TulayDriveMap?.motionActive?.())throw new Error('请先结束运动，再删除地图');
    if(!window.confirm('删除地图“'+this.map.name+'”？地图、点位与任务会保留在回收站，未保存编辑将放弃。'))return;
    await api('/api/v1/maps/'+this.map.id+'/archive',{expected_revision:this.map.revision});
    this.taskDirty=false;this.strokes=[];this.points=[];this.tasks=[];this.map=null;this.image=null;this.newTask();window.TulayNavigation.selectSaved(null);
    this.byId('managedMapTitle').textContent='选择一张保存地图';this.byId('managedMapMeta').textContent='';await this.refreshCatalog();this.paintPoints();toast('地图已移入回收站');
  },
  async refreshRecycle(){
    const identity=this.map?.id,key=this.key();
    const [maps,tasks]=await Promise.all([api('/api/v1/maps/archived'),identity?api('/api/v1/maps/'+identity+'/tasks?archived=1'):Promise.resolve({tasks:[]})]);
    const render=(container,items,restore)=>{
      container.replaceChildren();if(!items.length){container.textContent='暂无已删除记录';return;}
      for(const item of items){const row=document.createElement('div'),input=document.createElement('input');row.className='restore-row';row.dataset.resourceId=item.id;input.value=item.name;input.maxLength=80;input.setAttribute('aria-label','恢复后的名称：'+item.name);row.append(input,this.button('恢复',()=>restore(item,input.value)));container.append(row);}
    };
    render(this.byId('mapTrashList'),maps.maps,async(item,name)=>{await api('/api/v1/maps/'+item.id+'/restore',{name});await this.refreshCatalog();await this.refreshRecycle();toast('地图已恢复');});
    if(this.key()===key)render(this.byId('taskTrashList'),tasks.tasks,async(item,name)=>{await api('/api/v1/tasks/'+item.id+'/restore',{map_id:identity,name});this.tasks=(await api('/api/v1/maps/'+identity+'/tasks')).tasks;this.paintTasks();await this.refreshRecycle();toast('任务已恢复');});
  },
  renderDrive(ctx,project){
    if(!this.mapOnDrive())return;const points=this.steps.map(identity=>this.points.find(point=>point.id===identity)).filter(Boolean);
    ctx.save();ctx.font='11px sans-serif';ctx.textAlign='left';
    for(const point of this.points){if(this.steps.includes(point.id))continue;const [x,y]=project(point.x,point.y);ctx.beginPath();ctx.arc(x,y,6,0,Math.PI*2);ctx.fillStyle=point.id===this.pointId?'#cc9143':'#1688e8';ctx.fill();ctx.fillStyle=window.TulayConsole.theme==='dark'?'#dbe8f6':'#193d5c';ctx.fillText(this.pointLabel(point),x+9,y-8);}
    ctx.restore();if(!points.length)return;
    ctx.save();ctx.strokeStyle='#cc9143';ctx.lineWidth=1.8;ctx.setLineDash([5,5]);ctx.beginPath();
    points.forEach((point,index)=>{const p=project(point.x,point.y);index?ctx.lineTo(...p):ctx.moveTo(...p);});ctx.stroke();ctx.setLineDash([]);
    points.forEach((point,index)=>{const [x,y]=project(point.x,point.y);ctx.beginPath();ctx.arc(x,y,10,0,Math.PI*2);ctx.fillStyle=index===this.selectedStep?'#1688e8':'#fff8ed';ctx.fill();ctx.strokeStyle='#cc9143';ctx.stroke();
      ctx.fillStyle=index===this.selectedStep?'#fff':'#8b5d26';ctx.font='bold 10px sans-serif';ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(String(index+1),x,y);
      if(Number.isFinite(point.yaw)){ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+24*Math.cos(point.yaw),y-24*Math.sin(point.yaw));ctx.stroke();}
    });ctx.restore();
  },
  world(x,y){const b=this.canvas.getBoundingClientRect();return {x:this.camera.x+(x-b.width/2)/this.camera.scale,y:this.camera.y-(y-b.height/2)/this.camera.scale};},
  inside(p){if(!this.map)return false;const o=this.map.origin,a=o.yaw_rad,x=p.x-o.x_m,y=p.y-o.y_m,r=this.map.resolution_m;const u=(Math.cos(a)*x+Math.sin(a)*y)/r,v=(-Math.sin(a)*x+Math.cos(a)*y)/r;return u>=0 && v>=0 && u<this.map.width && v<this.map.height;},
  editAt(event){
    if(!this.image)return;
    const tool=this.byId('mapEditTool').value;if(tool==='pan')return;
    const b=this.canvas.getBoundingClientRect(),p=this.world(event.clientX-b.left,event.clientY-b.top);if(!this.inside(p))return;
    this.byId('managerCursor').textContent='map：'+p.x.toFixed(3)+', '+p.y.toFixed(3)+' m';
    if(tool==='point'){
      if(!this.picking && this.selectAt(p,this.camera.scale))return;
      if(this.picking){
        this.attempt(()=>this.addDrivePoint({x_m:p.x,y_m:p.y,yaw_rad:this.newPointYaw()}));
      }else{this.byId('waypointX').value=p.x.toFixed(3);this.byId('waypointY').value=p.y.toFixed(3);this.pendingPoint=p;}
    }
    else{
      const radius=Number(this.byId('mapBrushRadius').value);if(!Number.isFinite(radius) || radius<.01 || radius>1)return;
      const previous=this.strokes.at(-1);if(previous && Math.hypot(p.x-previous.x_m,p.y-previous.y_m)<radius/2)return;
      if(this.strokes.length>=100){toast('已达到100笔，请先保存编辑');return;}
      this.strokes.push({x_m:Number(p.x.toFixed(3)),y_m:Number(p.y.toFixed(3)),radius_m:radius,kind:tool});
    }this.draw();
  },
  resize(){const b=this.canvas.getBoundingClientRect();if(b.width<=0 || b.height<=0)return;const d=window.devicePixelRatio || 1;
    if(this.canvas.width!==Math.round(b.width*d))this.canvas.width=Math.round(b.width*d);if(this.canvas.height!==Math.round(b.height*d))this.canvas.height=Math.round(b.height*d);
    if(this.active && this.fitOnResize && this.map){this.fit();return;}this.draw();},
  fit(){if(!this.map)return;const m=this.map,b=this.canvas.getBoundingClientRect();if(b.width<=30 || b.height<=30){this.fitOnResize=true;return;}this.fitOnResize=false;const w=m.width*m.resolution_m,h=m.height*m.resolution_m,a=m.origin.yaw_rad;
    this.camera.x=m.origin.x_m+Math.cos(a)*w/2-Math.sin(a)*h/2;this.camera.y=m.origin.y_m+Math.sin(a)*w/2+Math.cos(a)*h/2;
    this.camera.scale=Math.max(.001,Math.min((b.width-30)/(Math.abs(Math.cos(a))*w+Math.abs(Math.sin(a))*h),(b.height-30)/(Math.abs(Math.sin(a))*w+Math.abs(Math.cos(a))*h),800));this.draw();},
  draw(){
    if(!this.ctx)return;const b=this.canvas.getBoundingClientRect();if(b.width<=0 || b.height<=0)return;
    const ctx=this.ctx,d=window.devicePixelRatio || 1,w=b.width,h=b.height,s=this.camera.scale;ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);
    this.byId('pendingMapEdits').textContent=this.strokes.length+' 笔未保存';if(!this.map || !this.image)return;
    const screen=(x,y)=>[w/2+(x-this.camera.x)*s,h/2-(y-this.camera.y)*s],m=this.map,o=screen(m.origin.x_m,m.origin.y_m);
    ctx.save();ctx.translate(...o);ctx.rotate(-m.origin.yaw_rad);ctx.translate(0,-m.height*m.resolution_m*s);ctx.scale(m.resolution_m*s,m.resolution_m*s);ctx.imageSmoothingEnabled=false;ctx.drawImage(this.image,0,0);ctx.restore();
    for(const stroke of this.strokes){const p=screen(stroke.x_m,stroke.y_m);ctx.fillStyle={occupied:'#132434',free:'#fff',unknown:'#cdcdcd'}[stroke.kind];ctx.beginPath();ctx.arc(...p,stroke.radius_m*s,0,2*Math.PI);ctx.fill();}
    const route=this.steps.map(id=>this.points.find(p=>p.id===id)).filter(Boolean);if(route.length){ctx.beginPath();route.forEach((p,i)=>{const v=screen(p.x,p.y);if(i===0)ctx.moveTo(...v);else ctx.lineTo(...v);});ctx.strokeStyle='#d39328';ctx.lineWidth=2;ctx.stroke();}
    ctx.font='11px sans-serif';for(const point of this.points){const p=screen(point.x,point.y);ctx.beginPath();ctx.arc(...p,5,0,Math.PI*2);ctx.fillStyle='#1689e8';ctx.fill();ctx.fillStyle=window.TulayConsole.theme==='dark'?'#dbe8f6':'#193d5c';ctx.fillText(point.name,p[0]+8,p[1]-6);}
    if(this.pendingPoint){const p=screen(this.pendingPoint.x,this.pendingPoint.y);ctx.strokeStyle='#d49326';ctx.lineWidth=2;ctx.strokeRect(p[0]-7,p[1]-7,14,14);}
  }
};
window.TulayMapManager.setup();
