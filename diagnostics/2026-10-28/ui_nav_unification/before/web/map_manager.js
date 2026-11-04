'use strict';
// Map/point/task workspace. All writes manage files and drafts, never motion.
window.TulayMapManager={
  maps:[],map:null,image:null,points:[],tasks:[],steps:[],strokes:[],pointId:null,taskId:null,
  camera:{x:0,y:0,scale:40},drag:null,active:false,
  byId(id){return document.getElementById(id);},
  async attempt(action){try{return await action();}catch(error){toast(error.message);return null;}},
  button(text,action){const b=document.createElement('button');b.type='button';b.textContent=text;b.addEventListener('click',()=>this.attempt(action));return b;},
  setup(){
    this.canvas=this.byId('managerMap');this.ctx=this.canvas.getContext('2d');
    new ResizeObserver(()=>this.resize()).observe(this.canvas);
    this.byId('saveMap').addEventListener('click',()=>this.byId('saveMapPanel').classList.remove('hidden'));
    this.byId('cancelSaveMap').addEventListener('click',()=>this.byId('saveMapPanel').classList.add('hidden'));
    this.byId('confirmSaveMap').addEventListener('click',()=>this.attempt(()=>this.saveCurrent()));
    this.byId('openMap').addEventListener('click',()=>this.attempt(async()=>{await this.refreshCatalog();this.byId('openMapPanel').classList.remove('hidden');}));
    this.byId('cancelOpenMap').addEventListener('click',()=>this.byId('openMapPanel').classList.add('hidden'));
    this.byId('importRosMap').addEventListener('click',()=>this.attempt(async()=>{
      const filename=this.byId('rosMapSelect').value;if(!filename)throw new Error('请先选择主控板上的 ROS 地图');
      const id=typeof crypto!=='undefined' && crypto.randomUUID?crypto.randomUUID():Date.now()+'_'+Math.random().toString(36).slice(2);
      const result=await api('/api/v1/maps/import',{filename,request_id:id});await this.refreshCatalog();
      this.byId('driveMapSelect').value=result.map.id;window.TulayNavigation.selectSaved(result.map);
      toast('ROS 地图已导入网页目录，原始文件保留；加载定位需另行操作');
    }));
    this.byId('confirmOpenMap').addEventListener('click',()=>this.attempt(async()=>{
      const id=this.byId('driveMapSelect').value;if(!id)throw new Error('请先保存并选择地图');
      const value=await api('/api/v1/maps/'+id);if(window.TulayNavigation.selectSaved(value.map))this.byId('openMapPanel').classList.add('hidden');
    }));
    this.byId('returnLiveMap').addEventListener('click',()=>{window.TulayNavigation.selectSaved(null);this.byId('openMapPanel').classList.add('hidden');});
    this.byId('mapRenderMode').addEventListener('change',()=>window.TulayNavigation.setMode(this.byId('mapRenderMode').value));
    this.byId('refreshMapCatalog').addEventListener('click',()=>this.attempt(()=>this.refreshCatalog()));
    this.byId('managedMapSelect').addEventListener('change',()=>this.attempt(()=>this.open(this.byId('managedMapSelect').value)));
    this.byId('viewManagedOnDrive').addEventListener('click',()=>{
      if(!this.map){toast('请先打开保存地图');return;}
      if(window.TulayNavigation.selectSaved(this.map))window.TulayConsole.show('drive');
    });
    this.byId('fitManagedMap').addEventListener('click',()=>this.fit());
    this.byId('mapEditTool').addEventListener('change',()=>{this.pendingPoint=null;this.draw();});
    this.byId('undoMapStroke').addEventListener('click',()=>{this.strokes.pop();this.draw();});
    this.byId('commitMapEdits').addEventListener('click',()=>this.attempt(async()=>{
      if(!this.map || !this.strokes.length)throw new Error('请先使用画笔编辑地图');
      const v=await api('/api/v1/maps/'+this.map.id+'/edits',{expected_revision:this.map.revision,strokes:this.strokes});
      await this.refreshCatalog();await this.open(v.map.id);toast('栅格编辑已保存为版本 '+v.map.revision+'；旧版本已保留');
    }));
    this.byId('renameManagedMap').addEventListener('click',()=>this.attempt(async()=>{
      if(!this.map)throw new Error('请先打开地图');
      const value=await api('/api/v1/maps/'+this.map.id+'/rename',{name:this.byId('managedMapName').value});
      this.map.name=value.map.name;this.byId('managedMapTitle').textContent=this.map.name;await this.refreshCatalog();toast('地图已重命名');
    }));
    this.byId('newWaypoint').addEventListener('click',()=>this.newPoint());
    this.byId('waypointForm').addEventListener('submit',event=>{event.preventDefault();this.attempt(()=>this.savePoint());});
    this.byId('newMapTask').addEventListener('click',()=>this.newTask());
    this.byId('executeMapTask').addEventListener('click',()=>this.attempt(async()=>{
      if(!this.map || !this.taskId)throw new Error('请先选中一条已保存地图任务');
      await window.TulayH7.executeTask(this.map,this.taskId);
    }));
    this.byId('mapTaskForm').addEventListener('submit',event=>{event.preventDefault();this.attempt(()=>this.saveTask());});
    this.canvas.addEventListener('pointerdown',e=>{
      if(!this.map || e.button!==0)return;this.canvas.setPointerCapture(e.pointerId);
      this.drag={x:e.clientX,y:e.clientY,startX:e.clientX,startY:e.clientY};this.editAt(e);
    });
    this.canvas.addEventListener('pointermove',e=>{
      if(!this.drag)return;
      if(this.byId('mapEditTool').value==='pan'){
        this.camera.x-=(e.clientX-this.drag.x)/this.camera.scale;this.camera.y+=(e.clientY-this.drag.y)/this.camera.scale;
      }else this.editAt(e);
      this.drag.x=e.clientX;this.drag.y=e.clientY;this.draw();
    });
    this.canvas.addEventListener('pointerup',()=>{this.drag=null;});this.canvas.addEventListener('pointercancel',()=>{this.drag=null;});
    this.canvas.addEventListener('wheel',e=>{e.preventDefault();this.camera.scale=Math.max(2,Math.min(800,this.camera.scale*Math.exp(-e.deltaY*.001)));this.draw();},{passive:false});
  },
  applyDriveSource(){window.TulayNavigation.activate();setTimeout(()=>resizeMap(),0);},
  activate(){this.active=true;this.resize();this.attempt(async()=>{await this.refreshCatalog();if(!this.map && this.maps.length)await this.open(this.maps[0].id);});},
  deactivate(){this.active=false;},
  async refreshCatalog(){
    const [value,ros]=await Promise.all([api('/api/v1/maps'),api('/api/v1/maps/importable')]);this.maps=value.maps || [];
    const rosSelect=this.byId('rosMapSelect'),previousRos=rosSelect.value;rosSelect.replaceChildren();
    const rosEmpty=document.createElement('option');rosEmpty.value='';rosEmpty.textContent=ros.maps?.length?'请选择 ROS 地图':'目录中暂无 ROS 地图';rosSelect.append(rosEmpty);
    for(const filename of ros.maps || []){const option=document.createElement('option');option.value=filename;option.textContent=filename;rosSelect.append(option);}
    rosSelect.value=(ros.maps || []).includes(previousRos)?previousRos:'';
    for(const id of ['managedMapSelect','driveMapSelect']){
      const select=this.byId(id),previous=select.value;select.replaceChildren();
      const empty=document.createElement('option');empty.value='';empty.textContent=this.maps.length?'请选择保存地图':'暂无保存地图';select.append(empty);
      for(const map of this.maps){const option=document.createElement('option');option.value=map.id;option.textContent=map.name+' · v'+map.revision;select.append(option);}
      select.value=this.maps.some(m=>m.id===previous)?previous:'';
    }
    if(this.map)this.byId('managedMapSelect').value=this.map.id;
  },
  async saveCurrent(){
    const n=window.TulayNavigation,meta=n.savedMap || n.liveValue?.map || n.value?.map;
    if(!meta)throw new Error('尚无可保存地图');
    const request={name:this.byId('saveMapName').value,source_version:meta.version,
      request_id:typeof crypto!=='undefined' && crypto.randomUUID?crypto.randomUUID():Date.now()+'_'+Math.random().toString(36).slice(2)};
    if(n.savedMap)request.source_map_id=n.savedMap.id;
    const value=await api('/api/v1/maps',request);this.byId('saveMapPanel').classList.add('hidden');
    await this.refreshCatalog();this.byId('managedMapSelect').value=value.map.id;toast(value.map.files?.available?'地图已保存到 '+value.map.files.directory:'地图已保存，可在“地图与任务管理”编辑或导出');
  },
  async open(identity){
    if(this.map && identity!==this.map.id && this.strokes.length && !window.confirm('有未保存的栅格编辑，是否放弃并切换地图？'))return;
    if(!identity){this.map=null;this.image=null;this.draw();return;}
    const serial=(this.openSerial || 0)+1;this.openSerial=serial;
    const [m,p,t]=await Promise.all([api('/api/v1/maps/'+identity),api('/api/v1/maps/'+identity+'/waypoints'),api('/api/v1/maps/'+identity+'/tasks')]);
    if(serial!==this.openSerial)return;
    this.map=m.map;this.image=null;this.byId('managerMapEmpty').textContent='地图图像读取中';this.byId('managerMapEmpty').classList.remove('hidden');this.points=p.waypoints;this.tasks=t.tasks;this.strokes=[];this.pendingPoint=null;this.newPoint();this.newTask();
    this.byId('managedMapTitle').textContent=this.map.name;this.byId('managedMapName').value=this.map.name;
    this.byId('managedMapMeta').textContent='版本 '+this.map.revision+' · '+this.map.width+' × '+this.map.height+' · '+this.map.resolution_m.toFixed(3)+' m/格 · '+this.map.frame_id;
    if(this.map.files?.available){this.byId('managedMapMeta').textContent+=' · 文件目录 '+this.map.files.directory;this.byId('managedMapMeta').title=this.map.files.yaml;}
    this.byId('managedMapExport').href='/api/v1/maps/'+identity+'/export';this.byId('managedMapSelect').value=identity;
    const key=identity+':'+this.map.revision;this.loadingKey=key;const image=new Image();
    image.onload=()=>{if(this.loadingKey!==key)return;this.image=image;this.byId('managerMapEmpty').classList.add('hidden');this.fit();};
    image.onerror=()=>{if(this.loadingKey===key)toast('保存地图图像读取失败');};image.src=this.map.image_url;
    this.paintPoints();this.paintTasks();this.draw();
  },
  newPoint(){this.pointId=null;this.pendingPoint=null;for(const id of ['waypointName','waypointX','waypointY','waypointYaw'])this.byId(id).value='';this.byId('waypointKind').value='navigation';this.draw();},
  async savePoint(){
    if(!this.map)throw new Error('请先选择保存地图');const angle=this.byId('waypointYaw').value.trim();
    if(!this.byId('waypointX').value.trim() || !this.byId('waypointY').value.trim())throw new Error('请点击地图或填写X、Y坐标');
    const value={map_id:this.map.id,map_revision:this.map.revision,name:this.byId('waypointName').value,
      x_m:Number(this.byId('waypointX').value),y_m:Number(this.byId('waypointY').value),yaw_rad:angle===''?null:Number(angle)*Math.PI/180,kind:this.byId('waypointKind').value};
    if(this.pointId)value.id=this.pointId;
    await api('/api/v1/waypoints',value);this.points=(await api('/api/v1/maps/'+this.map.id+'/waypoints')).waypoints;
    this.paintPoints();this.draw();toast('点位已保存；未发送运动目标');
  },
  paintPoints(){
    const list=this.byId('waypointList');list.replaceChildren();
    if(!this.points.length){list.textContent='暂无点位；选择“选取任务点”后点击地图。';return;}
    for(const point of this.points){
      const row=document.createElement('div');row.className='manager-list-row';
      row.append(this.button(point.name,()=>{
        this.pointId=point.id;this.byId('waypointName').value=point.name;this.byId('waypointX').value=point.x;this.byId('waypointY').value=point.y;
        this.byId('waypointYaw').value=point.yaw===null?'':Math.round(point.yaw*180/Math.PI);this.byId('waypointKind').value=point.kind;this.pendingPoint={x:point.x,y:point.y};this.draw();
      }),this.button('加入任务',()=>{if(this.steps.length>=20)throw new Error('一条任务最多20个点');this.steps.push(point.id);this.paintSteps();this.draw();}),
      this.button('移除',async()=>{await api('/api/v1/waypoints/'+point.id+'/archive',{map_id:this.map.id});this.points=this.points.filter(p=>p.id!==point.id);this.tasks=(await api('/api/v1/maps/'+this.map.id+'/tasks')).tasks;this.paintPoints();this.paintSteps();this.paintTasks();this.draw();}));list.append(row);
    }
  },
  newTask(){this.taskId=null;this.steps=[];this.byId('mapTaskName').value='';this.byId('mapTaskLoops').value='1';this.paintSteps();this.draw();},
  paintSteps(){
    const list=this.byId('mapTaskSteps');list.replaceChildren();if(!this.steps.length){list.textContent='从点位列表点击“加入任务”';return;}
    this.steps.forEach((id,index)=>{
      const row=document.createElement('div');row.className='manager-step';const name=document.createElement('span');name.textContent=(index+1)+'. '+(this.points.find(p=>p.id===id)?.name || '点位已移除');
      row.append(name,this.button('↑',()=>{if(index>0)[this.steps[index-1],this.steps[index]]=[this.steps[index],this.steps[index-1]];this.paintSteps();this.draw();}),
        this.button('↓',()=>{if(index<this.steps.length-1)[this.steps[index+1],this.steps[index]]=[this.steps[index],this.steps[index+1]];this.paintSteps();this.draw();}),
        this.button('移除',()=>{this.steps.splice(index,1);this.paintSteps();this.draw();}));list.append(row);
    });
  },
  async saveTask(){
    if(!this.map)throw new Error('请先打开地图');const value={map_id:this.map.id,map_revision:this.map.revision,name:this.byId('mapTaskName').value,waypoint_ids:this.steps,loops:Number(this.byId('mapTaskLoops').value)};
    if(this.taskId)value.id=this.taskId;await api('/api/v1/tasks',value);this.tasks=(await api('/api/v1/maps/'+this.map.id+'/tasks')).tasks;this.paintTasks();toast('任务草稿已保存；未启动导航');
  },
  paintTasks(){
    const list=this.byId('mapTaskList');list.replaceChildren();if(!this.tasks.length){list.textContent='暂无任务草稿';return;}
    for(const task of this.tasks)list.append(this.button(task.name+(task.needs_review?' · 地图已变更，需复核':''),()=>{
      this.taskId=task.id;this.steps=[...task.waypoint_ids];this.byId('mapTaskName').value=task.name;this.byId('mapTaskLoops').value=task.loops;this.paintSteps();this.draw();
    }));
  },
  world(x,y){const b=this.canvas.getBoundingClientRect();return {x:this.camera.x+(x-b.width/2)/this.camera.scale,y:this.camera.y-(y-b.height/2)/this.camera.scale};},
  inside(p){if(!this.map)return false;const o=this.map.origin,a=o.yaw_rad,x=p.x-o.x_m,y=p.y-o.y_m,r=this.map.resolution_m;const u=(Math.cos(a)*x+Math.sin(a)*y)/r,v=(-Math.sin(a)*x+Math.cos(a)*y)/r;return u>=0 && v>=0 && u<this.map.width && v<this.map.height;},
  editAt(event){
    if(!this.image)return;
    const tool=this.byId('mapEditTool').value;if(tool==='pan')return;
    const b=this.canvas.getBoundingClientRect(),p=this.world(event.clientX-b.left,event.clientY-b.top);if(!this.inside(p))return;
    this.byId('managerCursor').textContent='map：'+p.x.toFixed(3)+', '+p.y.toFixed(3)+' m';
    if(tool==='point'){this.byId('waypointX').value=p.x.toFixed(3);this.byId('waypointY').value=p.y.toFixed(3);this.pendingPoint=p;}
    else{
      const radius=Number(this.byId('mapBrushRadius').value);if(!Number.isFinite(radius) || radius<.01 || radius>1)return;
      const previous=this.strokes.at(-1);if(previous && Math.hypot(p.x-previous.x_m,p.y-previous.y_m)<radius/2)return;
      if(this.strokes.length>=100){toast('已达到100笔，请先保存编辑');return;}
      this.strokes.push({x_m:Number(p.x.toFixed(3)),y_m:Number(p.y.toFixed(3)),radius_m:radius,kind:tool});
    }this.draw();
  },
  resize(){const b=this.canvas.getBoundingClientRect();if(b.width<=0 || b.height<=0)return;const d=window.devicePixelRatio || 1;
    if(this.canvas.width!==Math.round(b.width*d))this.canvas.width=Math.round(b.width*d);if(this.canvas.height!==Math.round(b.height*d))this.canvas.height=Math.round(b.height*d);this.draw();},
  fit(){if(!this.map)return;const m=this.map,b=this.canvas.getBoundingClientRect(),w=m.width*m.resolution_m,h=m.height*m.resolution_m,a=m.origin.yaw_rad;
    this.camera.x=m.origin.x_m+Math.cos(a)*w/2-Math.sin(a)*h/2;this.camera.y=m.origin.y_m+Math.sin(a)*w/2+Math.cos(a)*h/2;
    this.camera.scale=Math.max(2,Math.min((b.width-30)/(Math.abs(Math.cos(a))*w+Math.abs(Math.sin(a))*h),(b.height-30)/(Math.abs(Math.sin(a))*w+Math.abs(Math.cos(a))*h),800));this.draw();},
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
