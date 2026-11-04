'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
const source=['console.js','map_manager.js','h7_gateway_ui.js'].map(name=>fs.readFileSync(path.join(root,'web',name),'utf8')).join('\n');
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(){
  const nodes=new Map(),requests=[],draws=[],timers=new Map();let generated=0,timer=0,confirm=true,holdTask=false,releaseTask=null;
  const map={id:'a'.repeat(32),revision:1,latest_revision:1,name:'车间',width:100,height:100,resolution_m:.1,origin:{x_m:0,y_m:0,yaw_rad:0},frame_id:'map',image_url:'/image'};
  const savedPoints=[],savedTasks=[];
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
    if(url==='/api/v1/maps')return {maps:[map]};if(url==='/api/v1/maps/importable')return {maps:[]};
    if(url.startsWith('/api/v1/maps/'+map.id+'/waypoints'))return {waypoints:JSON.parse(JSON.stringify(savedPoints))};
    if(url.startsWith('/api/v1/maps/'+map.id+'/tasks'))return {tasks:JSON.parse(JSON.stringify(savedTasks))};
    if(url.startsWith('/api/v1/maps/'+map.id))return {map:{...map}};
    if(url==='/api/v1/waypoints'){
      const point={id:data.id || 'b'.repeat(32),name:data.name,x:data.x_m,y:data.y_m,yaw:data.yaw_rad,kind:data.kind,map_id:data.map_id};
      const index=savedPoints.findIndex(p=>p.id===point.id);if(index<0)savedPoints.push(point);else savedPoints[index]=point;return {waypoint:{...point}};
    }
    if(url==='/api/v1/tasks'){
      const id=data.id || 'c'.repeat(32),task={id,name:data.name,waypoint_ids:[...data.waypoint_ids],loops:data.loops,map_revision:data.map_revision,needs_review:false};
      const index=savedTasks.findIndex(p=>p.id===id);if(index<0)savedTasks.push(task);else savedTasks[index]=task;
      if(holdTask)await new Promise(resolve=>releaseTask=resolve);return {task_id:id};
    }
    if(url==='/api/v1/navigation/tasks')return {job_id:'job-'+'d'.repeat(32),state:'GOAL_PENDING'};
    if(url.startsWith('/api/v1/jobs/'))return {state:'EXECUTING'};
    if(url.endsWith('/heartbeat'))return {accepted:true};
    throw new Error('unexpected endpoint '+url);
  }
  const context=vm.createContext({document:{hidden:false,body:{classList:{add(){}}},documentElement:{setAttribute(){}},getElementById:element,createElement:()=>element('generated-'+(++generated)),querySelectorAll:()=>[],addEventListener(){}},
    window:{location:{protocol:'http:',origin:'http://simulation'},addEventListener(){},confirm:()=>confirm,TulayNavigation:navigation,TulayDriveMap:{draw(){},resize(){}}},
    Image:class{},ResizeObserver:class{observe(){}},api,toast(message){element('toast').textContent=message},resizeMap(){},stopHeld(){},stateNames:{},authenticated:true,active:null,csrf:'simulation',
    localStorage:{getItem(){return null},setItem(){}},performance:{now:()=>1000},setTimeout(fn){timers.set(++timer,fn);return timer},clearTimeout(id){timers.delete(id)},setInterval(fn){timers.set(++timer,fn);return timer},clearInterval(id){timers.delete(id)},fetch(){throw new Error('no external fetch')},console});
  vm.runInContext(source,context);
  const manager=context.window.TulayMapManager,h7=context.window.TulayH7;
  return {manager,h7,context,map,navigation,element,requests,savedPoints,savedTasks,
    async open(){await manager.open(map.id,1);return manager},confirm(v){confirm=v},
    ready(){gateway={...gateway,readiness:{...gateway.readiness,localization_converged:true,navigation_nodes_active:true,can_send_goal:true,reasons:[]}};navigation.liveValue.gateway=gateway;h7.update(gateway)},
    holdSave(){holdTask=true},releaseSave(){releaseTask?.()},async click(id){for(const fn of element(id).events.click || [])await fn({preventDefault(){}});await flush();}};
}
(async()=>{
 const checks=[];
 {
  const f=fixture();await f.open();f.manager.addDrivePoint({x_m:1,y_m:2,yaw_rad:.3});f.manager.addDrivePoint({x_m:3,y_m:4,yaw_rad:.5});
  assert.equal(f.manager.steps.length,2);assert.equal(f.requests.filter(r=>r.data).length,0);assert.equal(f.manager.taskDirty,true);
  const editor=f.element('taskPanel');f.context.window.TulayConsole.show('navigation');await flush();assert.equal(editor.parentElement,f.element('navigationTaskSlot'));
  f.context.window.TulayConsole.show('drive');await flush();assert.equal(editor.parentElement,f.element('driveTaskSlot'));assert.equal(f.manager.steps.length,2);
  assert.equal(f.element('mapTaskName').value,'导航任务');checks.push('both pages move the same editor and retain ordered draft points without sending motion or writes');
 }
 {
  const f=fixture();await f.open();f.manager.addDrivePoint({x_m:1,y_m:2,yaw_rad:0});f.manager.addDrivePoint({x_m:2,y_m:3,yaw_rad:1});
  await f.manager.saveTask();assert.equal(f.savedPoints.length,2);assert.equal(f.savedTasks.length,1);assert.deepEqual(f.savedTasks[0].waypoint_ids,[...f.manager.steps]);
  assert.equal(f.manager.taskDirty,false);f.manager.selectPoint(f.manager.steps[0],0);f.element('waypointX').value='1.5';await f.manager.savePoint();
  assert.equal(f.manager.points.find(p=>p.id===f.manager.steps[0]).x,1.5);checks.push('task points use persistent map IDs and editing a point updates the shared route');
 }
 {
  const f=fixture();await f.open();f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});f.holdSave();const first=f.manager.saveTask(),second=f.manager.saveTask();assert.equal(first,second);
  await flush();f.releaseSave();await first;assert.equal(f.requests.filter(r=>r.url==='/api/v1/tasks').length,1);checks.push('duplicate save clicks share one pending transaction and do not duplicate tasks');
 }
 {
  const f=fixture();await f.open();f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});
  await assert.rejects(()=>f.manager.executeCurrent(),/未就绪/);assert(!f.requests.some(r=>r.url==='/api/v1/navigation/tasks'));
  f.ready();f.element('mapTaskLoops').value='0';await f.manager.executeCurrent();
  assert.equal(f.savedTasks[0].loops,0);assert.equal(f.requests.filter(r=>r.url==='/api/v1/navigation/tasks').length,1);
  assert(!f.requests.some(r=>r.url.startsWith('/api/control/')));checks.push('execution waits for readiness, persists the shared task and uses only the Nav2 task API');
 }
 {
  const f=fixture();await f.open();f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});f.confirm(false);
  const value=await f.manager.open('e'.repeat(32),1);assert.equal(value,null);assert.equal(f.manager.steps.length,1);checks.push('map switches cannot silently discard unsaved navigation points');
 }
 {
  const f=fixture();await f.open();f.manager.addDrivePoint({x_m:1,y_m:1,yaw_rad:0});f.h7.path=[{x_m:0,y_m:0}];f.manager.clearSteps();
  assert.equal(f.h7.goal,null);assert.equal(f.h7.path,null);assert.equal(f.element('previewNavGoal').disabled,true);assert.equal(f.element('executeNavGoal').disabled,true);
  f.manager.addDrivePoint({x_m:2,y_m:1,yaw_rad:0});f.h7.path=[{x_m:0,y_m:0}];f.manager.newTask();
  assert.equal(f.h7.goal,null);assert.equal(f.h7.path,null);checks.push('clearing or creating a task immediately removes the previous goal and preview');
 }
 assert.equal((html.match(/id="taskPanel"/g)||[]).length,1);assert(!html.includes('h7-nav-panel'));assert(!html.includes('id="startRoute"'));assert(!html.includes('id="executeMapTask"'));
 checks.push('normal navigation UI has one task editor and no duplicate legacy route execution surface');
 console.log(JSON.stringify({passed:checks.length,checks,simulated_only:true},null,2));
})().catch(error=>{console.error(error);process.exitCode=1});
