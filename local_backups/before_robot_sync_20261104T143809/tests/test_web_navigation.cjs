'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('web/navigation.js','utf8'),html=fs.readFileSync('web/index.html','utf8');
function fixture({encoderOnly=true}={}){
  let clock=1000,latency=0,fail=false,process=1,fresh=true,poseAt=()=>({x_m:1,y_m:2,yaw_rad:0}),toDisplay=(x,y)=>({x,y}),originYaw=0;
  const nodes=new Map(),requests=[],images=[],timers=new Map(),drawing=[],fitted=[];let timerId=0;
  const ctx=new Proxy({},{get:(_,key)=>(...args)=>drawing.push([key,...args]),set:()=>true});
  function element(id){
    if(!nodes.has(id))nodes.set(id,{id,textContent:'',checked:true,events:{},children:[],classList:{values:new Set(),add(v){this.values.add(v);},remove(v){this.values.delete(v);},toggle(v,on){on?this.values.add(v):this.values.delete(v);}},
      addEventListener(type,cb){this.events[type]=cb;},replaceChildren(){this.children=[];},append(...v){this.children.push(...v);}});
    return nodes.get(id);
  }
  let sample={available:true,data_ready:true,reasons:[],checks:[],map:{version:'a'.repeat(64),width:100,height:50,resolution_m:.1,frame_id:'map',origin:{x_m:2,y_m:3,yaw_rad:Math.PI/2}},
    pose:{x_m:1,y_m:2,yaw_rad:0,age_s:.01,frame_id:'map'},scan:{points:[[1,2]],age_s:.02,frame_id:'map'}};
  let cloud={available:true,age_s:.02,frame_id:'base_footprint',points:[[1,0,.7]]};
  let n;const drive={view(){const mapFrame=n?.frameMode==='map';const v={process,offline:mapFrame,fresh,scale:20,originYaw:mapFrame?0:originYaw,poseAt:at=>poseAt(at)};
      if(mapFrame){v.controlAlignment=n.alignment(v);v.mapAlignment=n.displayAlignment(v);}
      v.toDisplay=mapFrame?(x,y,yaw=0)=>n.wheelToMap(x,y,yaw,v):toDisplay;return v;},
    draw(){if(n)n.renderBackground(ctx,this.view(),(x,y)=>[400+x*20,250-y*20],800,500);},resize(){},changeFrame(){return true;},refresh(){},navigationChanged(){},fitRawPoints(p){fitted.push(p);},fitDisplayPoints(p){fitted.push(p);}};
  const context=vm.createContext({window:{TulayDriveMap:drive,TulayConsole:{view:'drive'}},
    document:{hidden:false,getElementById:element,createElement:()=>element('generated-'+nodes.size),addEventListener(){}},
    Image:class{constructor(){images.push(this);}},authenticated:true,AbortController,console,
    performance:{now:()=>clock},setTimeout(fn,ms){timers.set(++timerId,{fn,ms});return timerId;},clearTimeout(id){timers.delete(id);},
    fetch:async(url,options)=>{requests.push({url,options});clock+=latency;if(fail)throw new TypeError('network unavailable');return {ok:true,json:async()=>JSON.parse(JSON.stringify(url.includes('pointcloud')?cloud:sample))};}});
  vm.runInContext(source,context);n=context.window.TulayNavigation;n.encoderOnly=encoderOnly;
  return {n,drive,nodes,requests,images,drawing,fitted,element,ctx,
    clock(ms){clock+=ms;},latency(ms){latency=ms;},fail(v=true){fail=v;},sample(v){sample=v;},cloud(v){cloud=v;},value:()=>JSON.parse(JSON.stringify(sample)),
    pose(fn){poseAt=fn;},display(fn,yaw=0){toDisplay=fn;originYaw=yaw;},process(id){process=id;},fresh(value){fresh=value;}};
}
const near=(a,b)=>assert(Math.abs(a-b)<1e-8,`${a} != ${b}`);
(async()=>{
  const checks=[];
  {
    const f=fixture();f.n.active=true;await f.n.poll();await f.n.pollCloud();
    assert.equal(f.n.value.pose.x_m,1);assert.equal(f.requests.length,2);
    assert(f.requests.every(r=>r.url.startsWith('/api/v1/navigation/') && !r.options.method));
    checks.push('unified ROS layers only read status and cloud; no motion requests');
  }
  {
    const f=fixture(),v=f.value();v.pose.age_s=.4;v.scan.age_s=.4;f.sample(v);f.latency(200);f.n.active=true;await f.n.poll();
    assert.equal(f.n.value.pose,null);assert.equal(f.n.value.scan,null);assert.equal(f.n.lastPose,undefined);
    checks.push('late responses cannot revive expired map pose or scan');
  }
  {
    const f=fixture();f.n.active=true;await f.n.poll();f.clock(600);f.n.draw();
    assert.equal(f.n.value.pose,null);assert.equal(f.n.value.scan,null);assert.equal(f.n.value.data_ready,false);
    assert.equal(f.n.lastPose.x_m,1);assert.equal(f.n.canOverlay(),false);
    checks.push('map freshness expires without accepting the remembered pose for overlay');
  }
  {
    const f=fixture(),a=f.value().map;f.n.loadMap(a);f.images[0].onload();const image=f.n.image;
    f.n.loadMap({...a,version:'b'.repeat(64)});f.images[1].onerror();f.n.loadMap(null);
    assert.equal(f.n.image,image);assert.equal(f.n.version,a.version);
    f.n.mapAnchor={x:0,y:0,yaw:0,process:1};f.n.draw();assert(f.drawing.some(c=>c[0]==='drawImage' && c[1]===image));
    checks.push('missing updates and failed replacement images retain the existing aligned map');
  }
  {
    const f=fixture(),a=f.value().map,b={...a,version:'b'.repeat(64)};
    f.n.loadMap(a);f.n.loadMap(b);f.images[1].onload();f.images[0].onerror();
    assert.equal(f.n.version,b.version);assert.equal(f.n.mapError,false);
    checks.push('obsolete image errors cannot invalidate a newer successful map');
  }
  {
    const f=fixture(),rows=[{id:'fusion',label:'融合',ok:true}],container=f.element('checks');
    f.n.checks(container,rows);const item=container.children[0];f.n.checks(container,[{...rows[0],ok:false}]);
    assert.equal(container.children[0],item);assert.equal(item.children[1].textContent,'未就绪');
    checks.push('readiness rows update in place without rebuilding the DOM');
  }
  {
    const f=fixture(),v=f.value();v.checks=[{id:'fusion',label:'融合',ok:true,age_s:.01}];f.sample(v);f.n.active=true;await f.n.poll();
    f.clock(600);f.fail();await f.n.poll();
    assert.equal(f.n.value.pose,null);assert(f.element('navViewUpdated').textContent.includes('延迟'));
    checks.push('network delay keeps the map while expired pose is rejected');
  }
  {
    const f=fixture(),frame=f.n.align({x_m:10,y_m:20,yaw_rad:0},{x_m:1,y_m:2,yaw_rad:Math.PI/2}),p=f.n.transform([11,20],frame);
    near(p.x,1);near(p.y,3);near(frame.yaw,Math.PI/2);
    checks.push('map-to-wheel alignment uses both translation and rotation');
  }
  {
    const f=fixture();f.pose(()=>({x_m:2,y_m:3,yaw_rad:Math.PI/2}));f.display((x,y)=>({x:y-3,y:-(x-2)}),Math.PI/2);
    f.n.active=true;await f.n.pollCloud();const point=f.drawing.find(c=>c[0]==='fillRect');near(point[1],419);near(point[2],249);
    checks.push('cloud points use capture-time wheel pose and the same display-origin transform as the grid');
  }
  {
    const f=fixture();f.pose(()=>null);f.n.active=true;await f.n.pollCloud();f.drawing.length=0;f.n.draw();
    assert(!f.drawing.some(c=>c[0]==='fillRect'));assert(f.element('driveLayerStatus').textContent.includes('等待里程计'));
    checks.push('cloud without matching wheel pose is withheld instead of using a wrong coordinate frame');
  }
  {
    const f=fixture();f.n.active=true;await f.n.pollCloud();f.clock(1200);f.drawing.length=0;
    let out=f.n.renderBackground(f.ctx,f.drive.view(),(x,y)=>[400+x,250-y],800,500);assert(out.cloudCount>0);assert.equal(out.cloudFresh,false);
    f.clock(4000);out=f.n.renderBackground(f.ctx,f.drive.view(),(x,y)=>[400+x,250-y],800,500);assert.equal(out.cloudCount,0);
    checks.push('stale cloud is marked old, then removed after five seconds while the grid remains');
  }
  {
    const f=fixture();f.n.active=true;await f.n.poll();f.images[0].onload();f.n.fit();const p=f.fitted.at(-1);
    near(Math.min(...p.map(v=>v[0])),-3);near(Math.max(...p.map(v=>v[1])),13);
    assert(f.drawing.some(c=>c[0]==='rotate' && Math.abs(c[1]+Math.PI/2)<1e-8));
    checks.push('rotated map origins produce correct rendering and shared-view fit bounds');
  }
  {
    const f=fixture();f.n.active=true;await f.n.poll();
    const saved={...f.value().map,id:'saved-test',name:'保存地图',image_url:'/api/v1/maps/saved-test/image?revision=1'};
    assert(f.n.selectSaved(saved));assert.equal(f.n.value.pose,null);assert.equal(f.n.value.scan,null);assert.equal(f.n.value.data_ready,false);assert(f.n.wantsCloud());
    f.images.at(-1).onload();assert(f.n.mapBasis(f.drive.view()));f.n.selectSaved(null);assert.equal(f.n.mapBasis(f.drive.view()),null);
    assert(f.requests.every(r=>!r.options.method));
    checks.push('an unrelated saved map displays but cannot mix with live wheel or map coordinates');
  }
  {
    const f=fixture();f.pose(()=>({x_m:1,y_m:2,yaw_rad:Math.PI/2}));f.n.active=true;await f.n.poll();
    const saved={...f.value().map,id:'same-map',name:'匹配地图',revision:1,source_version:f.value().map.version,image_url:'/api/v1/maps/same-map/image?revision=1'};
    assert(f.n.selectSaved(saved));f.images.at(-1).onload();await new Promise(resolve=>setImmediate(resolve));await f.n.pollCloud();f.n.draw();assert(f.n.canOverlay());
    const view=f.drive.view(),frame=f.n.alignment(view),odom=f.n.mapToWheel(2,2,0,view),map=f.n.wheelToMap(odom.x_m,odom.y_m,odom.yaw_rad,view);
    near(frame.yaw,Math.PI/2);near(odom.x_m,1);near(odom.y_m,3);near(map.x,2);near(map.y,2);near(map.yaw,0);
    assert(f.drawing.some(c=>c[0]==='drawImage'));assert(f.drawing.some(c=>c[0]==='fillRect'));
    f.clock(600);f.n.draw();assert.equal(f.n.canOverlay(),false);
    checks.push('matched saved map overlays scan and converts position and yaw, then rejects stale pose');
  }
  {
    const f=fixture(),v=f.value();v.pose=null;v.scan=null;v.data_ready=false;f.sample(v);f.n.active=true;await f.n.poll();f.images[0].onload();
    assert(f.n.showLiveMap());f.drawing.length=0;f.n.draw();assert(f.drawing.some(c=>c[0]==='drawImage'));
    assert.equal(f.n.canOverlay(),false);assert(f.element('driveLayerStatus').textContent.includes('等待新鲜地图定位'));
    checks.push('live map remains visible without a pose and keeps motion overlay disabled');
  }
  {
    const f=fixture();f.n.active=true;await f.n.poll();const saved={...f.value().map,id:'matched',revision:1,source_version:f.value().map.version,image_url:'/saved'};
    f.n.selectSaved(saved);f.images.at(-1).onload();assert(f.n.canOverlay());await new Promise(resolve=>setImmediate(resolve));
    const changed=f.value();changed.map.version='b'.repeat(64);f.sample(changed);await f.n.poll();
    assert.equal(f.n.canOverlay(),false);assert.equal(f.n.value.pose,null);
    checks.push('map version change removes the unverified saved-map association');
  }
  {
    const f=fixture(),v=f.value();v.data_ready=false;f.sample(v);f.n.active=true;await f.n.poll();f.images[0].onload();f.n.showLiveMap();
    assert(f.n.value.pose);assert.equal(f.n.canOverlay(),false);
    checks.push('a pose alone cannot enable map control when the fusion or other required data is not ready');
  }
  {
    const f=fixture();f.n.active=true;await f.n.poll();await f.n.pollCloud();const a=f.requests[0].options.signal,b=f.requests[1].options.signal;f.n.deactivate();
    assert(a.aborted && b.aborted);assert.equal(f.n.active,false);
    checks.push('leaving the view aborts read-only requests without acquiring or releasing control');
  }
  {
    const f=fixture();f.n.active=true;await f.n.pollCloud();f.process(2);f.drawing.length=0;f.n.draw();
    assert(!f.drawing.some(c=>c[0]==='fillRect'));
    f.n.setMode('grid');const count=f.requests.length;await f.n.pollCloud();assert.equal(f.requests.length,count);
    checks.push('base-process changes reject old cloud anchors and grid-only mode suspends cloud traffic');
  }
  {
    const f=fixture(),v=f.value();v.map=null;v.pose=null;v.scan=null;v.data_ready=false;f.sample(v);f.n.active=true;await f.n.poll();await f.n.pollCloud();
    const out=f.n.renderBackground(f.ctx,f.drive.view(),(x,y)=>[400+x,250-y],800,500);assert(out.cloudCount>0);assert.equal(out.mapShown,false);
    checks.push('wheel-aligned point cloud remains available when SLAM map and fused map pose are absent');
  }
  {
    const f=fixture({encoderOnly:false});f.n.active=true;await f.n.poll();f.images[0].onload();
    assert.equal(f.n.frameMode,'map');const first=f.n.mapBasis(f.drive.view()),fitted=f.fitted.length;
    f.pose(()=>({x_m:30,y_m:-5,yaw_rad:1}));const changed=f.value();changed.pose={...changed.pose,x_m:10,y_m:8,yaw_rad:.8};f.sample(changed);await f.n.poll();
    assert.deepEqual(f.n.mapBasis(f.drive.view()),first);assert.equal(f.fitted.length,fitted);
    assert.equal(first.x,0);assert.equal(first.y,0);assert.equal(first.yaw,0);
    checks.push('normal navigation fixes the background in map coordinates while wheel motion and localization corrections update without refitting');
  }
  {
    const f=fixture({encoderOnly:false}),v=f.value();v.map.source_reference='c'.repeat(64);f.sample(v);f.n.active=true;await f.n.poll();
    f.n.selectSaved({...v.map,id:'same-session',revision:1,name:'保存背景',source_version:v.map.version,image_url:'/saved'});f.images.at(-1).onload();await new Promise(resolve=>setImmediate(resolve));
    const changed=f.value();changed.map.version='d'.repeat(64);f.sample(changed);await f.n.poll();assert(f.n.canOverlay());
    changed.map.source_reference='e'.repeat(64);f.sample(changed);await f.n.poll();assert.equal(f.n.canOverlay(),false);assert.equal(f.n.lastDisplayAlignment,null);
    checks.push('saved maps retain overlays across updates from one coordinate source but reject a restarted source');
  }
  {
    const f=fixture({encoderOnly:false});f.n.active=true;await f.n.poll();f.n.selectSaved({...f.value().map,id:'old-map',revision:1,name:'旧地图',image_url:'/saved'});f.images.at(-1).onload();
    assert.equal(f.n.canOverlay(),false);assert(f.n.startDisplayAlignment());assert(f.n.setDisplayAlignment({x:1,y:2},Math.PI/2));await new Promise(resolve=>setImmediate(resolve));await f.n.pollCloud();
    assert(f.n.canOverlay());const p=f.n.wheelToMap(2,2,0,f.drive.view());near(p.x,1);near(p.y,3);near(p.yaw,Math.PI/2);
    assert(f.n.renderBackground(f.ctx,f.drive.view(),(x,y)=>[400+x*20,250-y*20],800,500).cloudCount>0);
    assert(f.requests.every(r=>!r.options.method));f.fresh(false);assert.equal(f.n.canOverlay(),false);f.fresh(true);f.process(2);assert.equal(f.n.canOverlay(),false);
    checks.push('manual old-map alignment shows encoder and scan without writes and cannot survive stale encoders or a base restart');
  }
  {
    const f=fixture({encoderOnly:false});f.n.active=true;await f.n.poll();f.images.at(-1).onload();await f.n.pollCloud();
    f.clock(600);let view=f.drive.view(),result=f.n.renderBackground(f.ctx,view,(x,y)=>[400+x*20,250-y*20],800,500);
    assert.equal(f.n.canOverlay(),false);assert(view.mapAlignment.stale);assert(result.cloudCount>0);assert.equal(result.cloudFresh,false);
    assert.equal(f.n.mapToWheel(1,2,0,view),null);f.clock(6000);view=f.drive.view();assert(view.mapAlignment.stale);
    assert.equal(f.n.canOverlay(),false);assert.equal(f.n.mapToWheel(1,2,0,view),null);
    f.process(2);assert.equal(f.drive.view().mapAlignment,null);
    checks.push('localization gaps retain an estimated visual overlay without control permission and never across a base restart');
  }
  {
    const f=fixture({encoderOnly:false});f.n.active=true;await f.n.poll();f.images.at(-1).onload();
    const value=f.value();value.data_ready=false;value.scan=null;f.sample(value);await f.n.poll();
    const view=f.drive.view();assert(view.mapAlignment);assert.equal(f.n.canOverlay(),false);
    assert.equal(f.n.mapToWheel(1,2,0,view),null);
    checks.push('missing scans do not hide a valid map pose but keep strict motion alignment blocked');
  }
  {
    const f=fixture({encoderOnly:false});f.n.active=true;await f.n.poll();f.images.at(-1).onload();
    f.clock(600);assert(f.drive.view().mapAlignment.stale);
    await f.n.poll();assert(!f.drive.view().mapAlignment.stale);
    for(let i=0;i<4;i++){f.clock(200);await f.n.poll();}
    assert(!f.drive.view().mapAlignment.stale);
    checks.push('fresh synchronized localization immediately restores the deployed live overlay without an extra display delay');
  }
  {
    const f=fixture({encoderOnly:false});f.n.active=true;await f.n.poll();f.images.at(-1).onload();
    const saved={...f.value().map,id:'saved',revision:1,source_version:f.value().map.version,image_url:'/saved.png',name:'saved'};
    f.n.selectSaved(saved);f.images.at(-1).onload();assert(f.drive.view().mapAlignment);
    f.n.liveValue.gateway={active_map:{map_id:'different',map_revision:1},readiness:{map_loaded:true}};
    assert.equal(f.drive.view().mapAlignment,null);
    checks.push('a different active map invalidates a retained overlay immediately');
  }
  {
    const f=fixture();f.n.active=true;await f.n.poll();
    assert(f.requests[0].url.endsWith('scan_points=0'));assert.equal(f.requests[0].options.priority,'low');
    f.n.mode='map';await f.n.poll();assert(f.requests.at(-1).url.endsWith('scan_points=1'));
    assert.equal(f.n.pollDelay(),200);f.drive.motionActive=()=>true;assert.equal(f.n.pollDelay(),300);
    checks.push('display requests omit duplicate scans and reduce status refresh while motion owns the connection');
  }
  {
    const f=fixture();f.n.active=true;f.n.busy=true;await f.n.pollCloud();assert.equal(f.requests.length,0);
    f.n.busy=false;f.n.cloudBusy=true;await f.n.poll();assert.equal(f.requests.length,0);
    f.n.cloudBusy=false;f.element('navShowScan').checked=false;await f.n.pollCloud();assert.equal(f.requests.length,0);
    checks.push('status and cloud never occupy simultaneous display connections; disabling radar suspends cloud traffic');
  }
  assert.equal((html.match(/id="map"/g)||[]).length,1);assert(!html.includes('id="navigationMap"'));assert(!html.includes('id="driveMapSource"'));
  checks.push('driving page has one canvas and one coordinate interaction surface');
  assert(/id="navShowScan"[^>]*checked/.test(html));checks.push('scan overlay is enabled by default with a working opt-out switch');
  console.log(JSON.stringify({passed:checks.length,checks,simulated_only:true},null,2));
})().catch(e=>{console.error(e);process.exitCode=1;});
