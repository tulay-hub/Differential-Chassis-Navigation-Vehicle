'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
const source=['console.js','map_manager.js','h7_gateway_ui.js'].map(name=>fs.readFileSync(path.join(root,'web',name),'utf8')).join('\n');
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(shared={}){
  const nodes=new Map(),requests=[],draws=[],timers=new Map();let generated=0,timer=0,confirm=true,holdTask=false,releaseTask=null;
  const map={id:'a'.repeat(32),revision:1,latest_revision:1,name:'车间',width:100,height:100,resolution_m:.1,origin:{x_m:0,y_m:0,yaw_rad:0},frame_id:'map',image_url:'/image'};
  const savedPoints=shared.savedPoints || [],savedTasks=shared.savedTasks || [],storage=shared.storage || new Map();let mappingStopped=false,failPoints=false;
  const capture={id:'e'.repeat(32),captured_at_s:1000,map:{...map,version:'b'.repeat(64)}};
  function element(id){
    if(!nodes.has(id))nodes.set(id,{id,textContent:'',value:'',disabled:false,open:false,dataset:{},children:[],events:{},parentElement:null,
      classList:{values:new Set(),add(v){this.values.add(v)},remove(v){this.values.delete(v)},toggle(v,on){if(on===undefined)on=!this.values.has(v);on?this.values.add(v):this.values.delete(v)}},
      addEventListener(event,fn){(this.events[event] ||= []).push(fn)},setAttribute(){},removeAttribute(){},
      replaceChildren(){this.children=[]},append(...values){for(const value of values){if(value.parentElement)value.parentElement.children=value.parentElement.children.filter(v=>v!==value);value.parentElement=this;this.children.push(value)}},
      getBoundingClientRect(){return {width:800,height:550,left:0,top:0}},getContext(){return new Proxy({},{get:(_,name)=>(...args)=>draws.push([name,...args]),set:()=>true})},setPointerCapture(){},scrollIntoView(){}});
    const node=nodes.get(id);
    if(!node.valueNormalized){let value=String(node.value);Object.defineProperty(node,'value',{get(){return value},set(v){value=String(v)},configurable:true});node.valueNormalized=true;}
    return node;
  }
  for(const m of html.matchAll(/id="([^"]+)"/g))element(m[1]);element('driveTaskSlot').append(element('taskPanel'));
  element('goalHeadingMode').value='fixed';element('goalYaw').value='0';element('pointSupervisionSeconds').value='5';element('navGoalTimeout').value='600';element('navProgressTimeout').value='120';
  let gateway={available:true,mode:'IDLE',active_map:{map_id:map.id,map_revision:1},control_epoch:0,readiness:{map_loaded:true,inputs_ready:true,localization_initialized:true,localization_converged:false,navigation_nodes_active:false,can_send_goal:false,reasons:['未就绪']}};
  const navigation={savedMap:null,liveValue:{gateway},value:{pose:{yaw_rad:.2}},activate(){},deactivate(){},draw(){},selectSaved(value){this.savedMap=value;return true;}};
  async function api(url,data){
    requests.push({url,data:data?JSON.parse(JSON.stringify(data)):null});
    if(url==='/api/v1/navigation/readiness')return JSON.parse(JSON.stringify(gateway));
    if(url==='/api/v1/mapping/capture')return {capture};
    if(url==='/api/v1/mapping/captures/latest')return {capture};
    if(url==='/api/v1/mapping/stop'){
      gateway.managed_processes={mapping:false};mappingStopped=true;
      return {job_id:'job-'+'e'.repeat(32),state:'PENDING',mapping_capture:capture};
    }
    if(url==='/api/v1/maps' && data)return {map:{...map,id:'f'.repeat(32),name:data.name,version:data.source_version}};
    if(url==='/api/v1/maps')return {maps:[map]};if(url==='/api/v1/maps/importable')return {maps:[]};
    if(url.startsWith('/api/v1/maps/'+map.id+'/waypoints'))return {waypoints:JSON.parse(JSON.stringify(savedPoints))};
    if(url.startsWith('/api/v1/maps/'+map.id+'/tasks'))return {tasks:JSON.parse(JSON.stringify(savedTasks))};
    if(url.startsWith('/api/v1/maps/'+map.id))return {map:{...map}};
    if(url==='/api/v1/waypoints'){
      if(failPoints)throw Object.assign(new Error('保存失败'),{status:503});
      if(data.auto_name){let number=1;while(savedPoints.some(p=>p.name==='任务点 '+number))number++;data={...data,name:'任务点 '+number};}
      const prior=savedPoints.find(p=>p.id===data.id);if(prior && data.expected_edit_token!==prior.edit_token)throw Object.assign(new Error('点位已被其他客户端修改'),{status:409});
      const point={id:data.id || 'b'.repeat(32),name:data.name,x:data.x_m,y:data.y_m,yaw:data.yaw_rad,kind:data.kind,map_id:data.map_id,edit_token:String(Number(prior?.edit_token || 0)+1)};
      const index=savedPoints.findIndex(p=>p.id===point.id);if(index<0)savedPoints.push(point);else savedPoints[index]=point;return {waypoint:{...point}};
    }
    if(url==='/api/v1/tasks'){
      const id=data.id || 'c'.repeat(32),task={id,name:data.name,waypoint_ids:[...data.waypoint_ids],steps:data.steps?JSON.parse(JSON.stringify(data.steps)):undefined,loops:data.loops,map_revision:data.map_revision,needs_review:false};
      const index=savedTasks.findIndex(p=>p.id===id);if(index<0)savedTasks.push(task);else savedTasks[index]=task;
      if(holdTask)await new Promise(resolve=>releaseTask=resolve);return {task_id:id};
    }
    if(url==='/api/v1/navigation/tasks')return {job_id:'job-'+'d'.repeat(32),state:'GOAL_PENDING'};
    if(url.startsWith('/api/v1/jobs/'))return mappingStopped?{state:'SUCCEEDED',kind:'mapping_stop'}:{state:'EXECUTING'};
    if(url.endsWith('/heartbeat') || url.endsWith('/continue'))return {accepted:true};
    throw new Error('unexpected endpoint '+url);
  }
  const context=vm.createContext({document:{hidden:false,body:{classList:{add(){}}},documentElement:{setAttribute(){}},getElementById:element,createElement:()=>element('generated-'+(++generated)),querySelectorAll:()=>[],addEventListener(){}},
    window:{location:{protocol:'http:',origin:'http://simulation'},addEventListener(){},confirm:()=>confirm,TulayNavigation:navigation,TulayDriveMap:{draw(){},resize(){}}},
    Image:class{},ResizeObserver:class{observe(){}},api,toast(message){element('toast').textContent=message},resizeMap(){},stopHeld(){},stateNames:{},authenticated:true,active:null,csrf:'simulation',
    localStorage:{getItem(key){return storage.get(key) ?? null},setItem(key,value){storage.set(key,value)},removeItem(key){storage.delete(key)}},performance:{now:()=>1000},setTimeout(fn){timers.set(++timer,fn);return timer},clearTimeout(id){timers.delete(id)},setInterval(fn){timers.set(++timer,fn);return timer},clearInterval(id){timers.delete(id)},fetch(){throw new Error('no external fetch')},console});
  vm.runInContext(source,context);
  const manager=context.window.TulayMapManager,h7=context.window.TulayH7;
  return {manager,h7,context,map,navigation,element,requests,savedPoints,savedTasks,storage,draws,failPoints(value=true){failPoints=value},
    mapping(){gateway.managed_processes={mapping:true};h7.update(gateway)},capture,
    async open(){await manager.open(map.id,1);return manager},confirm(v){confirm=v},
    ready(){gateway={...gateway,readiness:{...gateway.readiness,localization_converged:true,navigation_nodes_active:true,can_send_goal:true,reasons:[]}};navigation.liveValue.gateway=gateway;h7.update(gateway)},
    holdSave(){holdTask=true},releaseSave(){releaseTask?.()},async click(id){for(const fn of element(id).events.click || [])await fn({preventDefault(){}});await flush();}};
}
(async()=>{
 const checks=[];
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});await f.manager.addDrivePoint({x_m:2,y_m:2,yaw_rad:0});
  f.manager.arrivalOptions(0).wait_s=2.5;f.manager.arrivalOptions(1).require_continue=true;
  const first=f.manager.steps[0];f.manager.swapSteps(0,1);assert.equal(f.manager.steps[1],first);
  assert.equal(f.manager.arrivalOptions(1).wait_s,2.5);assert.equal(f.manager.arrivalOptions(0).require_continue,true);
  await f.manager.saveTask();assert.equal(f.savedTasks[0].steps[0].require_continue,true);assert.equal(f.savedTasks[0].steps[1].wait_s,2.5);
  f.manager.newTask();const button=f.element('mapTaskList').children[0].children[0];await f.click(button.id);
  assert.equal(f.manager.arrivalOptions(0).require_continue,true);assert.equal(f.manager.arrivalOptions(1).wait_s,2.5);
  checks.push('arrival options follow each route occurrence when reordered and survive saved-task reload');
 }
 {
  const f=fixture();await f.open();f.h7.activeJob='job-'+'d'.repeat(32);f.h7.jobView={job_id:f.h7.activeJob,state:'WAITING_OPERATOR',wait_token:'e'.repeat(32)};
  await f.h7.continueTask();const request=f.requests.find(r=>r.url.endsWith('/continue'));assert.equal(request.data.wait_token,'e'.repeat(32));
  f.h7.jobView.state='EXECUTING';const count=f.requests.length;await assert.rejects(()=>f.h7.continueTask());assert.equal(f.requests.length,count);
  assert(html.includes('id="navigationLogDialog"'));assert(html.includes('id="openNavigationLog"'));
  checks.push('continue uses the current wait token only and the navigation-log dialog is a shared task control');
 }

 {
  const f=fixture();await f.open();
  const loc={initialized:true,covariance_ok:true,stable:false,scan_alignment:{passes:true,ratio:.95},operator_confirmed:true,method:'initial_pose'};
  const ready={map_loaded:true,inputs_ready:true,localization_initialized:true,localization_converged:true,navigation_nodes_active:true,can_send_goal:true,reasons:[]};
  const state={available:true,active_map:{map_id:f.map.id,map_revision:1},localization:loc,readiness:ready};
  f.h7.update(state);assert(f.element('localizationStatusText').textContent.includes('可连续导航'));
  assert.equal(f.element('startNav2').disabled,false);assert.equal(f.element('confirmLocalization').disabled,true);
  assert(!f.h7.confirmationReasons(state).some(x=>x.includes('稳定')));
  f.h7.update({...state,readiness:{...ready,inputs_ready:false,localization_converged:false,can_send_goal:false}});
  assert(f.element('localizationStatusText').textContent.includes('确认已保留'));
  assert(f.element('localizationStatusDetail').textContent.includes('无需每次导航重新定位'));
  checks.push('confirmed map sessions keep continuous-navigation UI through motion and temporary input gaps without repeated stabilization');
 }

 {
  const f=fixture();await f.open();f.mapping();f.manager.pendingCapture=f.capture;
  await f.manager.openSaveDialog('capture');
  assert(!f.requests.some(r=>r.url==='/api/v1/mapping/capture'));
  assert.equal(f.element('saveMapSource').value,'capture');
  f.element('saveMapName').value='固定停止结果';await f.manager.saveCurrent();assert.equal(f.manager.pendingCapture,null);
  checks.push('a delayed running-state snapshot never replaces the pinned stop result and a saved capture leaves pending state');
 }

 {
  const f=fixture();await f.open();f.h7.setInitial({x:1.25,y:2.5},Math.PI/4);
  assert.equal(f.h7.initialDraft.x_m,1.25);assert.equal(f.element('initialPoseX').value,'1.250');
  assert.equal(f.element('initialPoseYaw').value,'45.0');assert.equal(f.element('localizationTools').open,true);
  assert(!f.requests.some(r=>r.url==='/api/v1/localization/initial-pose'));
  assert(html.includes('id="localizationStatusText"'));assert(html.includes('class="goal-heading-panel"'));
  f.element('goalHeadingMode').value='none';assert.equal(f.manager.newPointYaw(),null);
  f.element('goalHeadingMode').value='fixed';f.element('goalYaw').value='90';assert.equal(f.manager.newPointYaw(),Math.PI/2);
  checks.push('deployed coarse-pose draft, localization status and target heading controls remain intact after rebase');
 }

 {
  const f=fixture();await f.open();f.mapping();await f.click('stopMapping');await flush();await flush();
  assert.equal(f.manager.pendingCapture.id,f.capture.id);assert.equal(f.element('saveMapSource').value,'capture');
  f.element('saveMapName').value='停止后的地图';await f.manager.saveCurrent();
  const save=f.requests.find(r=>r.url==='/api/v1/maps' && r.data);
  assert.equal(save.data.source_capture_id,f.capture.id);assert.equal(save.data.source_version,f.capture.map.version);
  assert(!('source_map_id' in save.data));checks.push('stop mapping preserves and selects its exact result instead of the previously opened map');
 }
 {
  const f=fixture();await f.open();await f.h7.load();
  assert(!f.requests.some(r=>r.url==='/api/v1/localization/start'));
  assert(f.element('toast').textContent.includes('已加载'));
  checks.push('loading the same already-active map keeps localization instead of restarting it');
 }
 {
  const f=fixture();await f.manager.openSaveDialog('capture');
  assert.equal(f.element('saveMapSource').value,'capture');assert.equal(f.requests.filter(r=>r.data).length,0);
  checks.push('refresh can recover a stopped mapping result through the read-only capture catalog');
 }
 {
  assert(!html.includes('id="mapAlignmentNotice"'));
  const localization=html.slice(html.indexOf('id="localizationTools"'),html.indexOf('id="mapViewTools"'));
  assert(!localization.includes('id="startNav2"'));
  assert(html.slice(html.indexOf('id="taskPanel"')).includes('id="startNav2"'));
  const metrics=html.slice(html.indexOf('<section id="encoderMetrics"'),html.indexOf('</section>',html.indexOf('<section id="encoderMetrics"')));
  for(const id of ['xValue','yValue','yawValue','distanceValue','actualLinear','leftRpm','rightRpm','voltage']){
    assert(metrics.includes('id="'+id+'"'));assert.equal((html.match(new RegExp('id="'+id+'"','g')) || []).length,1);
  }
  assert(html.indexOf('id="driveMapWorkspace"')<html.indexOf('id="encoderMetrics"'));
  checks.push('yellow banner is removed, navigation stays below localization and all eight status metrics share one compact group');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:2,yaw_rad:.3});await f.manager.addDrivePoint({x_m:3,y_m:4,yaw_rad:.5});
  assert.equal(f.manager.steps.length,2);assert.equal(f.requests.filter(r=>r.url==='/api/v1/waypoints' && r.data).length,2);assert.equal(f.manager.taskDirty,true);
  const editor=f.element('taskPanel');f.context.window.TulayConsole.show('navigation');await flush();assert.equal(editor.parentElement,f.element('navigationTaskSlot'));
  f.context.window.TulayConsole.show('drive');await flush();assert.equal(editor.parentElement,f.element('driveTaskSlot'));assert.equal(f.manager.steps.length,2);
  assert.equal(f.element('mapTaskName').value,'导航任务');checks.push('both pages move the same editor and retain ordered task steps while points are already saved without motion');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:2,yaw_rad:0});await f.manager.addDrivePoint({x_m:2,y_m:3,yaw_rad:1});
  await f.manager.saveTask();assert.equal(f.savedPoints.length,2);assert.equal(f.savedTasks.length,1);assert.deepEqual(f.savedTasks[0].waypoint_ids,[...f.manager.steps]);
  assert.equal(f.manager.taskDirty,false);f.manager.selectPoint(f.manager.steps[0],0);f.element('waypointX').value='1.5';await f.manager.savePoint();
  assert.equal(f.manager.points.find(p=>p.id===f.manager.steps[0]).x,1.5);checks.push('task points use persistent map IDs and editing a point updates the shared route');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});f.holdSave();const first=f.manager.saveTask(),second=f.manager.saveTask();assert.equal(first,second);
  await flush();f.releaseSave();await first;assert.equal(f.requests.filter(r=>r.url==='/api/v1/tasks').length,1);checks.push('duplicate save clicks share one pending transaction and do not duplicate tasks');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});
  await assert.rejects(()=>f.manager.executeCurrent(),/未就绪/);assert(!f.requests.some(r=>r.url==='/api/v1/navigation/tasks'));
  f.ready();f.element('mapTaskLoops').value='0';await f.manager.executeCurrent();
  assert.equal(f.savedTasks[0].loops,0);assert.equal(f.requests.filter(r=>r.url==='/api/v1/navigation/tasks').length,1);
  assert(!f.requests.some(r=>r.url.startsWith('/api/control/')));checks.push('execution waits for readiness, persists the shared task and uses only the Nav2 task API');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});f.confirm(false);
  const value=await f.manager.open('e'.repeat(32),1);assert.equal(value,null);assert.equal(f.manager.steps.length,1);checks.push('map switches cannot silently discard unsaved navigation points');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});f.h7.path=[{x_m:0,y_m:0}];f.manager.clearSteps();
  assert.equal(f.h7.goal,null);assert.equal(f.h7.path,null);assert.equal(f.element('previewNavGoal').disabled,true);assert.equal(f.element('executeNavGoal').disabled,true);
  await f.manager.addDrivePoint({x_m:2,y_m:1,yaw_rad:0});f.h7.path=[{x_m:0,y_m:0}];f.manager.newTask();
  assert.equal(f.h7.goal,null);assert.equal(f.h7.path,null);checks.push('clearing or creating a task immediately removes the previous goal and preview');
 }
 {
  const f=fixture();await f.open();f.element('goalHeadingMode').value='none';f.navigation.canOverlay=()=>true;
  f.context.window.TulayDriveMap.view=()=>({fresh:true,currentPose:()=>({x:1.234,y:2.345,yaw:.7})});
  await f.manager.addCurrentPoint();const point=f.manager.points.find(p=>p.id===f.manager.steps[0]);assert.equal(point.x,1.234);assert.equal(point.y,2.345);assert.equal(point.yaw,null);
  assert.equal(f.requests.filter(r=>r.url==='/api/v1/waypoints' && r.data).length,1);await f.manager.saveTask();assert.equal(f.savedPoints[0].yaw,null);
  f.ready();await f.manager.executeCurrent();assert.equal(f.requests.filter(r=>r.url==='/api/v1/navigation/tasks').length,1);
  checks.push('current displayed position immediately saves one point with optional orientation and executes only through the Nav2 API');
 }
 {
  const f=fixture();await f.open();assert.throws(()=>f.manager.addCurrentPoint(),/对齐|定位/);assert.equal(f.manager.steps.length,0);
  checks.push('unknown current map position is rejected instead of recording an origin point');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:2,yaw_rad:null});
  f.manager.arrivalOptions(0).wait_s=3;f.manager.arrivalOptions(0).require_continue=true;f.manager.paintSteps();
  const reloaded=fixture(f);await reloaded.open();
  assert.equal(reloaded.manager.steps.length,1);assert.equal(reloaded.manager.steps[0],f.manager.steps[0]);
  assert.equal(reloaded.manager.arrivalOptions(0).wait_s,3);assert.equal(reloaded.manager.arrivalOptions(0).require_continue,true);
  assert.equal(reloaded.manager.taskDirty,true);assert.equal(reloaded.requests.filter(r=>r.data).length,0);
  assert.equal(reloaded.requests.filter(r=>r.url==='/api/v1/navigation/tasks').length,0);
  reloaded.manager.newTask();reloaded.manager.renderDrive(reloaded.element('map').getContext('2d'),(x,y)=>[x,y]);
  assert(reloaded.draws.some(v=>v[0]==='fillText' && v[1]==='任务点 1'));
  assert(reloaded.manager.selectAt({x:1,y:2},40));assert.equal(reloaded.manager.pointId,f.manager.steps[0]);
  reloaded.element('waypointX').value='1.5';await reloaded.manager.savePoint();assert.equal(f.savedPoints[0].x,1.5);
  checks.push('a fresh client restores its local ordered draft and arrival options, while all server-saved points remain visible and editable outside a task without motion');
 }
 {
  const f=fixture();await f.open();f.failPoints();await assert.rejects(()=>f.manager.addDrivePoint({x_m:1,y_m:2,yaw_rad:0}),/保存失败/);
  assert.equal(f.manager.steps.length,0);assert.equal(f.manager.points.length,0);assert.equal(f.manager.pointWrites,0);
  f.failPoints(false);await Promise.all([f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0}),f.manager.addDrivePoint({x_m:2,y_m:2,yaw_rad:0})]);
  assert.equal(JSON.stringify(f.manager.steps.map(id=>f.manager.points.find(p=>p.id===id).x)),JSON.stringify([1,2]));
  assert.notEqual(f.savedPoints[0].name,f.savedPoints[1].name);
  checks.push('failed saves never leave phantom task points and rapid additions are serialized in click order');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});
  const other=fixture({savedPoints:f.savedPoints,savedTasks:f.savedTasks});await other.open();
  other.manager.selectPoint(f.savedPoints[0].id);other.element('waypointX').value='1.8';await other.manager.savePoint();
  f.element('waypointY').value='1.6';await assert.rejects(()=>f.manager.savePoint(),/其他客户端/);
  assert.equal(f.savedPoints[0].x,1.8);assert.equal(f.savedPoints[0].y,1);
  await f.manager.refreshWorkspace();assert.equal(f.manager.pointId,null);f.manager.selectPoint(f.savedPoints[0].id);assert.equal(f.element('waypointX').value,'1.8');
  checks.push('two clients cannot silently overwrite a selected point; explicit refresh loads the current authoritative record for editing');
 }
 {
  const f=fixture();await f.open();await f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});await f.manager.saveTask();
  f.savedTasks[0].name='另一客户端的新任务名';f.savedTasks[0].loops=3;
  const reloaded=fixture(f);await reloaded.open();assert.equal(reloaded.element('mapTaskName').value,'另一客户端的新任务名');assert.equal(reloaded.element('mapTaskLoops').value,'3');
  reloaded.manager.picking=true;await reloaded.manager.refreshWorkspace({quiet:true});assert.equal(reloaded.manager.picking,true);
  f.savedTasks[0].loops=4;await reloaded.manager.refreshWorkspace({quiet:true});assert.equal(reloaded.element('mapTaskLoops').value,'4');
  reloaded.element('mapTaskName').value='本页未保存编辑';reloaded.manager.taskDirty=true;
  f.savedTasks[0].name='远端再次修改';await reloaded.manager.refreshWorkspace({quiet:true});assert.equal(reloaded.element('mapTaskName').value,'本页未保存编辑');
  checks.push('restored saved tasks use the latest server record, unchanged polling leaves picking intact, and dirty local drafts are retained');
 }
 assert.equal((html.match(/id="taskPanel"/g)||[]).length,1);assert(!html.includes('h7-nav-panel'));assert(!html.includes('id="startRoute"'));assert(!html.includes('id="executeMapTask"'));
 checks.push('normal navigation UI has one task editor and no duplicate legacy route execution surface');
 console.log(JSON.stringify({passed:checks.length,checks,simulated_only:true},null,2));
})().catch(error=>{console.error(error);process.exitCode=1});
