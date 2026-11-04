'use strict';
// Independent read-only map view. No motion API is called from this module.
window.TulayNavigation={
  active:false,busy:false,timer:null,epoch:0,request:null,value:null,image:null,version:null,
  camera:{x:0,y:0,scale:45},drag:null,
  byId(id){return document.getElementById(id);},
  setup(){
    this.canvas=this.byId('navigationMap');this.ctx=this.canvas.getContext('2d');
    this.backBuffer=document.createElement('canvas');this.backContext=this.backBuffer.getContext('2d');
    this.checkViews=new WeakMap();
    this.byId('navFitMap').addEventListener('click',()=>this.fit());
    for(const id of ['navShowScan','navShowRobot'])this.byId(id).addEventListener('change',()=>this.draw());
    new ResizeObserver(()=>this.resize()).observe(this.canvas);
    this.canvas.addEventListener('pointerdown',e=>{
      this.drag={x:e.clientX,y:e.clientY,startX:e.clientX,startY:e.clientY};this.canvas.setPointerCapture(e.pointerId);
    });
    this.canvas.addEventListener('pointermove',e=>{
      if(!this.drag)return;
      this.camera.x-=(e.clientX-this.drag.x)/this.camera.scale;
      this.camera.y+=(e.clientY-this.drag.y)/this.camera.scale;
      this.drag.x=e.clientX;this.drag.y=e.clientY;this.draw();
    });
    this.canvas.addEventListener('pointerup',e=>{
      if(this.drag && Math.hypot(e.clientX-this.drag.startX,e.clientY-this.drag.startY)<5){
        const b=this.canvas.getBoundingClientRect(),p=this.screenToWorld(e.clientX-b.left,e.clientY-b.top);
        this.byId('navCursor').textContent='map：X '+p.x.toFixed(3)+' m，Y '+p.y.toFixed(3)+' m · 只读';
      }
      this.drag=null;
    });
    this.canvas.addEventListener('pointercancel',()=>{this.drag=null;});
    this.canvas.addEventListener('wheel',e=>{e.preventDefault();this.camera.scale=Math.min(800,Math.max(2,this.camera.scale*Math.exp(-e.deltaY*.001)));this.draw();},{passive:false});
    document.addEventListener('visibilitychange',()=>{if(document.hidden)this.deactivate();else if(window.TulayConsole.view==='navigation')this.activate();});
  },
  activate(){if(this.active)return;this.active=true;this.resize();this.poll();},
  deactivate(){this.active=false;this.epoch++;clearTimeout(this.timer);clearTimeout(this.expireTimer);this.request?.abort();},
  async poll(){
    if(!this.active || this.busy || typeof authenticated==='undefined' || !authenticated)return;
    this.busy=true;const epoch=this.epoch,started=performance.now();this.request=new AbortController();
    const timeout=setTimeout(()=>this.request?.abort(),1400);
    try{
      const response=await fetch('/api/v1/navigation/status',{signal:this.request.signal,cache:'no-store'});
      if(!response.ok)throw new Error('地图数据服务暂不可用');
      const value=await response.json();
      if(epoch!==this.epoch)return;
      const received=performance.now(),latency=(received-started)/1000;
      // Do not display a once-fresh pose from a delayed HTTP response.
      for(const key of ['pose','scan'])if(value[key]){
        if(!Number.isFinite(value[key].age_s) || value[key].age_s+latency>.5)value[key]=null;
        else value[key].age_s+=latency;
      }
      for(const row of value.checks || [])if(Number.isFinite(row.age_s))row.age_s+=latency;
      this.value=value;this.receivedAt=received;this.transportDelayed=false;
      if(value.pose){this.lastPose={...value.pose};this.lastPoseAt=received;}
      this.paint(value);this.loadMap(value.map);this.draw();
    }catch(error){
      if(epoch===this.epoch){this.transportDelayed=true;this.draw();this.paint(this.value);}
    }finally{
      clearTimeout(timeout);this.busy=false;
      if(this.active)this.timer=setTimeout(()=>this.poll(),Math.max(0,100-(performance.now()-started)));
    }
  },
  paint(value){
    const p=value?.pose;
    const shown=p || this.lastPose;
    this.byId('navReadinessLabel').textContent=value?.data_ready && p?'定位数据就绪 · 只读':'定位数据未就绪';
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
    if(!map){if(!this.image)this.byId('navMapEmpty').classList.remove('hidden');return;}
    this.byId('navMapInfo').textContent=map.width+' × '+map.height+' 栅格 · '+map.resolution_m.toFixed(3)+' m/格 · '+map.frame_id;
    if(map.version===this.version || map.version===this.loading)return;
    if(this.failedVersion===map.version && performance.now()<(this.nextImageRetry || 0))return;
    this.loading=map.version;const img=new Image();
    img.onload=()=>{
      if(this.loading!==map.version)return;
      const first=!this.image;this.image=img;this.imageMap=map;this.version=map.version;this.loading=null;this.mapError=false;
      this.byId('navMapEmpty').classList.add('hidden');this.byId('navMapVersion').textContent='地图版本 '+map.version.slice(0,10);
      if(first)this.fit();else this.draw();
    };
    img.onerror=()=>{
      if(this.loading!==map.version)return;
      this.loading=null;this.failedVersion=map.version;this.nextImageRetry=performance.now()+1000;this.mapError=true;
      if(!this.image){this.byId('navMapEmpty').textContent='地图图像读取失败，正在重试';this.byId('navMapEmpty').classList.remove('hidden');}
      else this.byId('navViewUpdated').textContent='地图更新延迟 · 保留上一版地图';
    };
    img.src='/api/v1/maps/current/image?version='+encodeURIComponent(map.version);
  },
  screenToWorld(x,y){const b=this.canvas.getBoundingClientRect();return {x:this.camera.x+(x-b.width/2)/this.camera.scale,y:this.camera.y-(y-b.height/2)/this.camera.scale};},
  resize(){const b=this.canvas.getBoundingClientRect(),ratio=window.devicePixelRatio || 1;if(b.width<=0 || b.height<=0)return;
    const w=Math.max(1,Math.round(b.width*ratio)),h=Math.max(1,Math.round(b.height*ratio));
    if(this.canvas.width!==w)this.canvas.width=w;if(this.canvas.height!==h)this.canvas.height=h;this.draw();},
  fit(){
    const m=this.imageMap;if(!m)return;
    const w=m.width*m.resolution_m,h=m.height*m.resolution_m,a=m.origin.yaw_rad,b=this.canvas.getBoundingClientRect();
    this.camera.x=m.origin.x_m+Math.cos(a)*w/2-Math.sin(a)*h/2;
    this.camera.y=m.origin.y_m+Math.sin(a)*w/2+Math.cos(a)*h/2;
    this.camera.scale=Math.max(2,Math.min((b.width-40)/(Math.abs(Math.cos(a))*w+Math.abs(Math.sin(a))*h),(b.height-40)/(Math.abs(Math.sin(a))*w+Math.abs(Math.cos(a))*h),800));this.draw();
  },
  draw(){
    if(!this.ctx)return;
    const b=this.canvas.getBoundingClientRect(),d=window.devicePixelRatio || 1,w=b.width,h=b.height,s=this.camera.scale;
    if(w<=0 || h<=0)return;
    const ctx=this.backContext,bw=Math.max(1,Math.round(w*d)),bh=Math.max(1,Math.round(h*d));
    if(this.backBuffer.width!==bw)this.backBuffer.width=bw;if(this.backBuffer.height!==bh)this.backBuffer.height=bh;
    const palette=window.TulayConsole.mapPalette();ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);
    const screen=(x,y)=>[w/2+(x-this.camera.x)*s,h/2-(y-this.camera.y)*s];
    const m=this.imageMap;
    if(this.image && m){
      const o=screen(m.origin.x_m,m.origin.y_m);ctx.save();ctx.translate(...o);ctx.rotate(-m.origin.yaw_rad);ctx.translate(0,-m.height*m.resolution_m*s);ctx.scale(m.resolution_m*s,m.resolution_m*s);ctx.imageSmoothingEnabled=false;ctx.drawImage(this.image,0,0);ctx.restore();
    }
    const elapsed=(performance.now()-(this.receivedAt ?? -Infinity))/1000;let expired=false;
    for(const key of ['pose','scan'])if(this.value?.[key] && this.value[key].age_s+elapsed>.5){this.value[key]=null;expired=true;}
    for(const row of this.value?.checks || [])if(row.ok && Number.isFinite(row.age_s) && row.age_s+elapsed>(row.max_age_s ?? (row.id==='bridge'?1.5:.5))){row.ok=false;expired=true;}
    if(expired){this.value.data_ready=false;const message='等待更新：位姿、扫描或状态已过期';if(!this.value.reasons.includes(message))this.value.reasons.push(message);this.paint(this.value);}
    if(this.value?.scan && this.byId('navShowScan').checked && this.imageMap?.frame_id===this.value.scan.frame_id){ctx.fillStyle='#e87330';for(const [x,y] of this.value.scan.points){const p=screen(x,y);ctx.fillRect(p[0]-1,p[1]-1,2.5,2.5);}}
    const p=this.imageMap?.frame_id===this.value?.pose?.frame_id && this.value?.pose;
    if(p && this.byId('navShowRobot').checked){
      const o=screen(p.x_m,p.y_m),shape=this.value.outline || {length_m:.68,width_m:.54,center_x_m:0,center_y_m:0};
      ctx.save();ctx.translate(...o);ctx.rotate(-p.yaw_rad);ctx.strokeStyle=palette.car;ctx.fillStyle=palette.car+'25';ctx.lineWidth=2;
      const x=(shape.center_x_m-shape.length_m/2)*s,y=-(shape.center_y_m+shape.width_m/2)*s;
      ctx.fillRect(x,y,shape.length_m*s,shape.width_m*s);ctx.strokeRect(x,y,shape.length_m*s,shape.width_m*s);
      ctx.beginPath();ctx.moveTo(.25*s,0);ctx.lineTo(.08*s,-.08*s);ctx.lineTo(.08*s,.08*s);ctx.closePath();ctx.fillStyle=palette.car;ctx.fill();ctx.restore();
    }
    this.ctx.setTransform(1,0,0,1,0,0);this.ctx.globalCompositeOperation='copy';this.ctx.drawImage(this.backBuffer,0,0);this.ctx.globalCompositeOperation='source-over';
    clearTimeout(this.expireTimer);if(this.active && (this.value?.pose || this.value?.scan))this.expireTimer=setTimeout(()=>this.draw(),100);
  }
};
window.TulayNavigation.setup();
