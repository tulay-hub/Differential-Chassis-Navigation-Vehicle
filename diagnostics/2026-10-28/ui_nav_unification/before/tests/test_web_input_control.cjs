'use strict';
// Run the real input handlers with an isolated clock, DOM and HTTP mock.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const source=['telemetry.js','console.js','app.js'].map(name=>fs.readFileSync(path.join(root,'web',name),'utf8')).join('\n');
const html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
const flush=()=>new Promise(resolve=>setImmediate(resolve));
async function fixture() {
  let clock=1000, nextTimer=0, nextLease=0, token=0;
  const timers=new Map(), nodes=new Map(), events={}, requests=[];
  let server={state:'DISABLED',owner:null,allow_motion:true,feedback_age_s:.01,web_age_s:.01,
    process_id:1,feedback:{},odometry:{x_m:0,y_m:0,yaw_rad:0,distance_total_m:0}};
  let lease=null, holdAcquire=false, finishAcquire=null, completeNext=false, failStatus=false, failPoint=false, plannedRoute=null, plannedLoops=1;
  let sequenceMode=false,holdFirstManual=false,holdAllManual=false,finishFirstManual=null;
  function element(id) {
    if(!nodes.has(id))nodes.set(id,{id,textContent:'',value:'2',disabled:false,dataset:{},events:{},
      classList:{add(){},remove(){},toggle(){}},setAttribute(){},setPointerCapture(){},
      addEventListener(type,fn){(this.events[type] ||= []).push(fn);},
      getBoundingClientRect(){return {left:0,top:0,width:700,height:562};},
      getContext(){return new Proxy({},{get:()=>()=>{}});}});
    return nodes.get(id);
  }
  for(const m of html.matchAll(/id="([^"]+)"/g))element(m[1]);
  const drive=['forward','backward','spin_left','spin_right','arc_left','arc_right'].map(action=>
    Object.assign(element('drive-'+action),{dataset:{drive:action}}));
  const modes=['hold','timed'].map(mode=>Object.assign(element('mode-'+mode),{dataset:{controlMode:mode}}));
  const presets=['l','m','h'].map(preset=>Object.assign(element('preset-'+preset),{dataset:{preset}}));
  const response=(value,ok=true)=>({ok,status:ok?200:401,json:async()=>value});
  async function fetch(url,init={}) {
    const body=init.body?JSON.parse(init.body):{};
    requests.push({url,body});
    if(url==='/api/session')return response({error:'login required'},false);
    if(url==='/api/control/acquire') {
      if(server.state==='STOPPING')return response({waiting:true,status:{...server}});
      plannedRoute=body.route || null;plannedLoops=body.loops ?? 1;
      sequenceMode=body.manual_sequence===true;
      lease='lease-'+(++nextLease);
      const grant={lease,token:'token-'+(++token),goal_token:'mock-goal'};
      if(sequenceMode)grant.manual_sequence=true;
      if(holdAcquire) {holdAcquire=false;return new Promise(resolve=>{finishAcquire=()=>resolve(response(grant));});}
      return response(grant);
    }
    if(url==='/api/control/release') {
      if(lease===body.lease){lease=null;server={...server,state:server.state==='RUNNING'?'STOPPING':'DISABLED',owner:null};}
      return response({});
    }
    if(url==='/api/control/point_start' || url==='/api/control/point_heartbeat') {
      if(failPoint && url.endsWith('point_heartbeat')){failPoint--;throw new TypeError('reply lost');}
      server={...server,state:'RUNNING',owner:'mock-web'};
      const point={lease,state:completeNext?'completed':'running',phase:'drive',distance_m:.2,remaining_s:plannedRoute && plannedLoops===0?null:90,reason:'done',
        target:plannedRoute?.[0],route:plannedRoute?{index:1,total:plannedRoute.length,lap:1,loops:plannedLoops}:null};
      completeNext=false;
      return response({point,status:{...server},sequence:body.sequence});
    }
    if(url==='/api/control/command') {
      assert.equal(body.lease,lease);
      if(completeNext){completeNext=false;lease=null;server={...server,state:'STOPPING',owner:null};return response({completed:true});}
      server={...server,state:'RUNNING',owner:'mock-web'};
      if(sequenceMode){
        const reply={accepted:true,sequence:body.sequence,status:{...server}};
        if(holdAllManual)return new Promise(()=>{});
        if(holdFirstManual && body.sequence===0){holdFirstManual=false;return new Promise(resolve=>{finishFirstManual=()=>resolve(response(reply));});}
        return response(reply);
      }
      return response({token:'token-'+(++token),status:{...server}});
    }
    if(url.startsWith('/api/status') && failStatus){failStatus=false;throw new TypeError('display refresh failed');}
    if(url.startsWith('/api/status'))return response({status:{...server},mine:Boolean(lease),trail:[]});
    return response({});
  }
  const context=vm.createContext({
    document:{hidden:false,getElementById:element,querySelectorAll(selector){
      return selector==='[data-drive]'?drive:selector==='[data-control-mode]'?modes:selector==='[data-preset]'?presets:[];
    },addEventListener(type,fn){(events[type] ||= []).push(fn);},body:{classList:{add(){}}}},
    window:{location:{protocol:'http:'},devicePixelRatio:1,addEventListener(type,fn){(events[type] ||= []).push(fn);}},
    navigator:{sendBeacon(url){requests.push({url,beacon:true});return true;}},localStorage:{setItem(){},getItem(){return null;}},Blob,AbortController,
    ResizeObserver:class{observe(){}},performance:{now:()=>clock},fetch,console,
    setTimeout(fn,ms){const id=++nextTimer;timers.set(id,{fn,when:clock+ms});return id;},
    clearTimeout(id){timers.delete(id);}
  });
  vm.runInContext(source,context);await flush();timers.clear();requests.length=0;
  const evaluate=code=>vm.runInContext(code,context);
  evaluate('authenticated=true;csrf="mock";metadata={max_timed_motion_s:10,max_point_distance_m:1,point_timeout_s:90}');
  element('pointSupervisionSeconds').value='5';
  function readiness(state='DISABLED',mine=false) {
    server={...server,state,owner:mine?'mock-web':null};
    context.sample={...server};context.mine=mine;evaluate('updateReadiness(sample,mine)');
  }
  readiness();
  function emit(type,props={}) {
    const event={key:'',code:'',repeat:false,button:0,pointerId:1,target:{tagName:'BODY'},preventDefault(){},...props};
    for(const fn of events[type] || [])fn(event);
  }
  async function advance(ms) {
    const end=clock+ms;
    for(let count=0;count<200;count++) {
      const due=[...timers].filter(([,t])=>t.when<=end).sort((a,b)=>a[1].when-b[1].when)[0];
      if(!due)break;
      clock=due[1].when;timers.delete(due[0]);due[1].fn();await flush();
    }
    clock=end;await flush();
  }
  async function click(id,type='click',props={}) {
    for(const fn of element(id).events[type] || [])fn({button:0,pointerId:1,preventDefault(){},...props});
    await flush();
  }
  return {context,evaluate,element,requests,emit,advance,click,readiness,
    commands:()=>requests.filter(r=>r.url==='/api/control/command'),
    delayAcquire(){holdAcquire=true;},finishAcquire(){finishAcquire();},completeNext(){completeNext=true;},failStatus(){failStatus=true;},failPoint(count=1){failPoint=count;},
    delayFirstManual(){holdFirstManual=true;},finishFirstManual(){finishFirstManual();},delayAllManual(){holdAllManual=true;}};
}

(async()=>{
  const results=[];
  {
    const f=await fixture();f.evaluate('metadata.presets={l:{name:"低速",linear_mps:.03,angular_radps:.12},m:{name:"中速",linear_mps:.13,angular_radps:.4},h:{name:"高速",linear_mps:.25,angular_radps:.7}}');
    for(const [key,linear,angular] of [['l',.03,.12],['m',.13,.4],['h',.25,.7]]){
      await f.click('preset-'+key);assert.equal(f.evaluate('settings.linear_mps'),linear);assert.equal(f.evaluate('settings.angular_radps'),angular);
    }
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    results.push('web speed presets update values without requesting motion');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true');f.delayFirstManual();f.emit('keydown',{key:'ArrowUp'});await flush();
    await f.advance(240);assert(f.commands().length>=4);assert.deepEqual(f.commands().slice(0,4).map(r=>r.body.sequence),[0,1,2,3]);
    f.emit('keydown',{key:'ArrowLeft'});await f.advance(80);assert.equal(f.commands().at(-1).body.action,'arc_left');
    f.emit('keyup',{key:'ArrowLeft'});f.emit('keyup',{key:'ArrowUp'});await flush();
    const count=f.commands().length;f.finishFirstManual();await flush();await f.advance(300);
    assert.equal(f.evaluate('active'),null);assert.equal(f.commands().length,count);
    assert(f.requests.some(r=>r.url==='/api/control/release'));
    results.push('sequenced manual commands continue during one slow response and never resume after key release');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true');f.delayAllManual();f.emit('keydown',{key:'w'});await flush();await f.advance(1300);
    assert.equal(f.commands().length,4);assert.equal(f.evaluate('active'),null);
    assert(f.requests.some(r=>r.url==='/api/control/release'));
    results.push('manual requests are bounded and missing all replies cancels and releases the lease');
  }
  {
    const f=await fixture();f.emit('keydown',{key:'ArrowUp'});await flush();
    assert.equal(f.commands().at(-1).body.action,'forward');
    f.emit('keydown',{key:'ArrowLeft'});await f.advance(80);
    assert.equal(f.commands().at(-1).body.action,'arc_left');
    f.emit('keyup',{key:'ArrowLeft'});await f.advance(80);
    assert.equal(f.commands().at(-1).body.action,'forward');
    assert.equal(f.requests.filter(r=>r.url==='/api/control/acquire').length,1);
    assert.equal(f.requests.filter(r=>r.url==='/api/control/release').length,0);
    f.emit('keyup',{key:'ArrowUp'});await flush();assert.equal(f.evaluate('active'),null);
    results.push('arrow combinations switch continuously with one lease and release stops');
  }
  {
    const f=await fixture();f.emit('keydown',{key:'w'});await flush();
    f.context.old={state:'STOPPING',owner:null,allow_motion:true,feedback_age_s:.01,web_age_s:.01};
    f.evaluate('updateReadiness(old,false,900)');assert(f.evaluate('active'));
    results.push('older polling response cannot cancel a newer successful command');
  }
  {
    const f=await fixture();f.readiness('STOPPING');f.emit('keydown',{key:'w'});await flush();
    assert.equal(f.commands().length,0);assert.equal(f.evaluate('active.phase'),'waiting');
    f.emit('keyup',{key:'w'});await flush();f.readiness();await f.advance(300);
    assert.equal(f.commands().length,0);assert.equal(f.evaluate('active'),null);
    results.push('release while waiting for stop prevents delayed movement');
  }
  {
    const f=await fixture();f.readiness('STOPPING');f.emit('keydown',{key:'w'});await flush();
    f.readiness();await f.advance(100);assert.equal(f.commands().length,1);
    results.push('a genuinely held new input starts once stopping is confirmed');
  }
  {
    const f=await fixture();f.delayAcquire();f.emit('keydown',{key:'w'});await flush();
    f.emit('keyup',{key:'w'});f.emit('keydown',{key:'d'});f.finishAcquire();await flush();await flush();
    assert.equal(f.commands().length,1);assert.equal(f.commands()[0].body.action,'spin_right');
    assert(f.requests.some(r=>r.url==='/api/control/release' && r.body.lease==='lease-1'));
    results.push('late acquire is released before the next input can acquire');
  }
  {
    const f=await fixture();await f.click('mode-timed');f.element('motionDuration').value='0.2';
    await f.click('drive-forward');assert.equal(f.requests.find(r=>r.url==='/api/control/acquire').body.duration_s,.2);
    assert(f.evaluate('active.timed'));await f.click('drive-forward','pointerup');assert(f.evaluate('active'));
    await f.advance(200);assert.equal(f.evaluate('active'),null);
    const count=f.commands().length;await f.advance(500);assert.equal(f.commands().length,count);
    results.push('timed click survives pointer release and stops without replay at its deadline');
  }
  {
    const f=await fixture();await f.click('mode-timed');await f.click('drive-forward');
    f.emit('blur');assert.equal(f.evaluate('active'),null);
    assert(f.requests.some(r=>r.beacon));const count=f.commands().length;await f.advance(200);assert.equal(f.commands().length,count);
    results.push('losing focus cancels timed movement immediately');
  }
  {
    const f=await fixture();f.context.view={status:{state:'DISABLED',owner:null,allow_motion:true,
      feedback_age_s:.01,web_age_s:.01,process_id:1,feedback:{},odometry:{x_m:2,y_m:3,yaw_rad:Math.PI/2,distance_total_m:4}},trail:[],mine:false};
    f.evaluate('render(view)');await f.click('setOrigin');await f.click('mapGoalToggle');
    await f.click('map','pointerdown',{clientX:369,clientY:281});
    await f.click('map','pointerup',{clientX:369,clientY:281});
    const request=f.requests.find(r=>r.url==='/api/control/acquire');
    assert(Math.abs(request.body.target.x_m-2)<1e-9);assert(Math.abs(request.body.target.y_m-3.2)<1e-9);
    assert(f.requests.some(r=>r.url==='/api/control/point_start'));
    assert.equal(f.commands().length,0);
    f.completeNext();await f.advance(120);assert.equal(f.evaluate('active'),null);
    results.push('map click converts display origin back to odom and completion releases control');
  }
  {
    const f=await fixture();f.context.view={status:{state:'DISABLED',owner:null,allow_motion:true,
      feedback_age_s:.01,web_age_s:.01,process_id:1,feedback:{},odometry:{x_m:0,y_m:0,yaw_rad:0,distance_total_m:0}},trail:[],mine:false};
    f.evaluate('render(view)');await f.click('mapGoalToggle');
    await f.click('map','pointerdown',{clientX:350,clientY:281});
    await f.click('map','pointermove',{clientX:380,clientY:281});
    await f.click('map','pointerup',{clientX:380,clientY:281});
    assert.equal(f.commands().length,0);
    results.push('dragging the map never starts point movement');
  }
  {
    const f=await fixture();f.evaluate('pendingRelease=new Promise(()=>{});globalOperation("estop")');await flush();
    assert(f.requests.some(r=>r.url==='/api/control/estop'));
    results.push('software estop sends immediately even if a prior release is stalled');
  }
  {
    const f=await fixture();f.context.view={status:{state:'DISABLED',owner:null,allow_motion:true,
      feedback_age_s:.01,web_age_s:.01,process_id:1,feedback:{},odometry:{x_m:0,y_m:0,yaw_rad:0,distance_total_m:0}},trail:[],mine:false};
    f.evaluate('render(view)');await f.click('mapGoalToggle');f.evaluate('odomFresh=false');
    await f.click('map','pointerdown',{clientX:369,clientY:281});
    await f.click('map','pointerup',{clientX:369,clientY:281});
    assert(f.requests.some(r=>r.url.startsWith('/api/status')));
    assert(f.evaluate('active.target'));
    f.failStatus();f.evaluate('poll()');await flush();assert(f.evaluate('active.target'));
    f.failPoint();await f.advance(120);assert(f.evaluate('active.target'));
    await f.advance(120);assert(f.evaluate('odomFresh'));
    f.emit('blur');assert.equal(f.evaluate('active'),null);
    results.push('fresh state is fetched before selection; transient display and goal reply failures do not cancel local goal; blur still cancels');
  }
  {
    const f=await fixture();f.context.view={status:{state:'DISABLED',owner:null,allow_motion:true,
      feedback_age_s:.01,web_age_s:.01,process_id:1,feedback:{},odometry:{x_m:2,y_m:3,yaw_rad:Math.PI/2,distance_total_m:4}},trail:[],mine:false};
    f.evaluate('render(view)');await f.click('setOrigin');
    f.element('goalHeadingMode').value='fixed';f.element('goalYaw').value='0';
    await f.click('mapGoalToggle');await f.click('map','pointerdown',{clientX:369,clientY:281});
    await f.click('map','pointerup',{clientX:369,clientY:281});
    const request=f.requests.find(r=>r.url==='/api/control/acquire');
    assert(Math.abs(request.body.target.yaw_rad-Math.PI/2)<1e-9);
    assert(f.element('goalYaw').disabled);
    results.push('specified display-frame heading converts to raw odom and is locked for the active goal');
  }
  {
    const f=await fixture();f.element('goalHeadingMode').value='fixed';f.element('goalYaw').value='200';
    assert.throws(()=>f.evaluate('targetWithHeading({x_m:0,y_m:0})'),/-180/);
    f.element('goalYaw').value='';assert.throws(()=>f.evaluate('targetWithHeading({x_m:0,y_m:0})'),/-180/);
    f.element('goalHeadingMode').value='free';
    assert.equal(f.evaluate('targetWithHeading({x_m:0,y_m:0}).yaw_rad'),undefined);
    f.evaluate('pose={x:0,y:0,yaw:-Math.PI/2};odomFresh=true');
    await f.click('useCurrentHeading');
    assert.equal(f.element('goalHeadingMode').value,'fixed');assert.equal(f.element('goalYaw').value,'-90.0');
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    results.push('invalid angles are rejected, unspecified heading stays compatible, current-heading shortcut sends no motion');
  }
  {
    const f=await fixture();f.context.view={status:{state:'DISABLED',owner:null,allow_motion:true,
      feedback_age_s:.01,web_age_s:.01,process_id:1,feedback:{},odometry:{x_m:0,y_m:0,yaw_rad:0,distance_total_m:0}},trail:[],mine:false};
    f.evaluate('render(view)');await f.click('snapGrid');await f.click('editRoute');
    for(const x of [399,444]){await f.click('map','pointerdown',{clientX:x,clientY:281});await f.click('map','pointerup',{clientX:x,clientY:281});}
    assert.equal(f.evaluate('routePoints.length'),2);assert.equal(f.evaluate('routePoints[0].x_m'),.5);assert.equal(f.evaluate('routePoints[1].x_m'),1);
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    await f.click('undoRoute');assert.equal(f.evaluate('routePoints.length'),1);
    await f.click('clearRoute');assert.equal(f.evaluate('routePoints.length'),0);
    results.push('grid snapping adds exact visible-grid route points; edit, undo and clear send no motion');
    for(const x of [399,444]){await f.click('map','pointerdown',{clientX:x,clientY:281});await f.click('map','pointerup',{clientX:x,clientY:281});}
    f.element('routeLoops').value='0';await f.click('startRoute');
    const acquire=f.requests.find(r=>r.url==='/api/control/acquire');
    assert.equal(acquire.body.route.length,2);assert.equal(acquire.body.loops,0);assert.equal(acquire.body.target,undefined);
    assert.equal(f.evaluate('active.endTimer'),undefined);assert(f.evaluate('active.route'));
    assert(f.element('routeLoops').disabled);f.emit('blur');assert.equal(f.evaluate('active'),null);
    results.push('continuous route starts only explicitly, has no browser overall timer, locks editing and cancels on blur');
  }
  {
    const f=await fixture();f.evaluate('displayOrigin={x:2,y:3,yaw:Math.PI/2};camera={x:0,y:0,scale:95,follow:false};gridSnap=true');
    const target=f.evaluate('pointFromCanvas(399,281)');
    assert(Math.abs(target.x_m-2)<1e-9);assert(Math.abs(target.y_m-3.5)<1e-9);
    results.push('snap is applied in the displayed grid before conversion to raw odom');
  }
  {
    const f=await fixture();f.element('goalHeadingMode').value='free';
    f.evaluate('updateGoalHeadingControls()');
    assert(f.element('goalHeadingHint').textContent.includes('前进或倒车'));
    assert(f.element('goalYaw').disabled);
    f.evaluate('startHeld("go_to_point","point",{target:targetWithHeading({x_m:-.2,y_m:0,yaw_rad:1})})');
    await flush();
    const request=f.requests.find(r=>r.url==='/api/control/acquire');
    assert.equal(request.body.target.yaw_rad,undefined);
    assert.equal(request.body.target.x_m,-.2);
    f.evaluate('active.point.travel_direction="reverse";paintHeld()');
    assert(f.element('motionCountdown').textContent.includes('倒车驶向目标'));
    f.emit('blur');
    results.push('position-only mode discards stale heading, permits reverse requests and displays reverse progress');
  }
  {
    const f=await fixture();f.element('pointSupervisionSeconds').value='3';
    f.evaluate('startHeld("go_to_point","point",{target:{x_m:.4,y_m:0}})');await flush();
    assert.equal(f.requests.find(r=>r.url==='/api/control/acquire').body.supervision_timeout_s,3);
    assert(f.element('pointSupervisionSeconds').disabled);
    f.element('pointSupervisionSeconds').value='1';f.failPoint(100);
    await f.advance(1600);assert(f.evaluate('active.target'));
    assert.equal(f.evaluate('active.supervision_timeout_s'),3);
    await f.advance(1700);assert.equal(f.evaluate('active'),null);
    assert(f.element('toast').textContent.includes('3秒'));
    results.push('selected supervision timeout is sent, frozen per task and survives 1s before cancelling at selected deadline');
  }
  {
    const f=await fixture();f.element('pointSupervisionSeconds').value='0';
    f.evaluate('startHeld("go_to_point","point",{target:{x_m:.4,y_m:0}})');await flush();
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    results.push('invalid supervision seconds cannot acquire or start movement');
  }
  {
    const f=await fixture();f.evaluate('render({status:latestControl.status,mine:false,trail:[]});statusRefreshFailed()');
    assert.equal(f.element('connectionLabel').textContent,'实时连接');
    await f.advance(1800);f.evaluate('statusRefreshFailed()');
    assert(f.element('connectionLabel').textContent.includes('延迟'));
    assert.equal(f.evaluate('canControl'),false);assert.equal(f.evaluate('odomFresh'),false);
    await f.advance(1500);f.evaluate('statusRefreshFailed()');
    assert(f.element('connectionLabel').textContent.includes('网络连接中断'));
    f.evaluate('render({status:latestControl.status,mine:false,trail:[]})');
    assert.equal(f.element('connectionLabel').textContent,'实时连接');
    results.push('isolated status failure does not flicker offline; sustained silence disables fresh controls and then shows reconnecting');
  }
  {
    const f=await fixture();f.evaluate('latestControlAt=-Infinity;render({status:latestControl.status,mine:false,trail:[]},performance.now()-700)');
    assert.equal(f.evaluate('canControl'),false);assert.equal(f.evaluate('odomFresh'),false);
    assert(f.element('connectionLabel').textContent.includes('反馈延迟'));
    results.push('slow transport reply is not accepted as fresh odometry or a disconnected HTTP server');
  }
  {
    const f=await fixture();f.evaluate("window.TulayConsole.show('api')");
    f.emit('keydown',{key:'ArrowUp'});await flush();assert.equal(f.commands().length,0);
    f.evaluate("window.TulayConsole.show('drive')");f.emit('keydown',{key:'ArrowUp'});await flush();
    assert.equal(f.commands().length,1);f.evaluate("window.TulayConsole.show('network')");await flush();
    assert.equal(f.evaluate('active'),null);assert(f.requests.some(r=>r.url==='/api/control/release'));
    results.push('non-driving tabs block movement keys and leaving manual drive releases control');
  }
  {
    const f=await fixture();
    const before=f.evaluate('JSON.stringify({settings,pose,camera,routePoints,sequence})');
    assert.equal(f.evaluate('window.TulayConsole.theme'),'light');
    await f.click('themeToggle');assert.equal(f.evaluate('window.TulayConsole.theme'),'dark');
    await f.click('themeToggle');assert.equal(f.evaluate('window.TulayConsole.theme'),'light');
    assert.equal(f.evaluate('JSON.stringify({settings,pose,camera,routePoints,sequence})'),before);
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    results.push('theme changes preserve coordinates and motion settings without requesting control');
  }
  {
    const f=await fixture();
    for(const [voltage,expected] of [[40,0],[49.2,50],[58.4,100],[38,0],[60,100],[52,65]])
      assert.equal(f.evaluate('window.TulayConsole.batteryPercentage('+voltage+')'),expected);
    for(const expression of ['null','undefined','NaN','Infinity','"52"','0','-1'])
      assert.equal(f.evaluate('window.TulayConsole.batteryPercentage('+expression+')'),null);
    results.push('battery voltage endpoints, midpoint and range limits are correct; invalid readings remain unknown');
  }
  {
    const f=await fixture();
    f.evaluate('render({status:{...latestControl.status,feedback:{bus_voltage_V:49.2}},mine:false,trail:[]})');
    assert.equal(f.element('batteryPercent').textContent,'50%');
    f.evaluate('render({status:{...latestControl.status,feedback_age_s:.8,feedback:{bus_voltage_V:58.4}},mine:false,trail:[]})');
    assert.equal(f.element('batteryPercent').textContent,'--%');
    f.evaluate('render({status:{...latestControl.status,state:"OFFLINE",feedback:{bus_voltage_V:58.4}},mine:false,trail:[]})');
    assert.equal(f.element('batteryPercent').textContent,'--%');
    f.evaluate('render({status:{...latestControl.status,state:"DISABLED",feedback_age_s:.01,feedback:{bus_voltage_V:58.4}},mine:false,trail:[]})');
    assert.equal(f.element('batteryPercent').textContent,'100%');
    f.evaluate('window.TulayConsole.connection({mode:"HTTP",age_ms:1600,reconnects:1})');
    assert.equal(f.element('batteryPercent').textContent,'--%');
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    results.push('header battery follows fresh feedback, hides offline or silent data and recovers without requesting control');
  }
  {
    const f=await fixture();
    for(const [voltage,level] of [[40,'critical'],[41.84,'critical'],[43.68,'low'],[49.2,'normal']]) {
      f.evaluate('window.TulayConsole.updateBattery('+voltage+',true)');
      assert.equal(f.element('batteryIndicator').dataset.level,level);
    }
    f.evaluate('window.TulayConsole.updateBattery(null,false)');
    assert.equal(f.element('batteryIndicator').dataset.level,'unknown');
    results.push('low battery color thresholds and unknown indicator are consistent');
  }
  {
    const f=await fixture();
    f.evaluate('window.TulayNavigation={savedMap:{id:"offline"},byId:()=>({checked:true}),renderBackground(){}};rawOdom={...latestControl.status.odometry};mapSelect=true;routePoints=[{x_m:.2,y_m:0}];paintOdometry()');
    await f.click('map','pointerdown',{clientX:370,clientY:281});await f.click('map','pointerup',{clientX:370,clientY:281});
    await f.click('startRoute');f.evaluate('startHeld("go_to_point","point",{target:{x_m:.2,y_m:0}})');await flush();
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    assert(f.element('mapGoalToggle').disabled && f.element('startRoute').disabled && f.element('setOrigin').disabled);
    results.push('offline maps block pointer goals, route starts and direct point acquisition without blocking manual controls');
  }
  {
    const f=await fixture();f.evaluate('metadata.max_point_distance_m=5;rawOdom={...latestControl.status.odometry};odomFresh=true;routePoints=[{x_m:0,y_m:0},{x_m:4,y_m:0},{x_m:8,y_m:0}];updateRouteControls()');
    f.element('routeLoops').value='2';await f.click('startRoute');
    assert(f.element('toast').textContent.includes('闭合段不能超过 5 米'));
    assert.equal(f.requests.filter(r=>r.url==='/api/control/acquire').length,0);
    results.push('a loop whose closing leg exceeds the configured five metres is blocked before acquisition');
  }
  {
    const f=await fixture();f.context.view={status:{state:'DISABLED',owner:null,allow_motion:true,
      feedback_age_s:.01,web_age_s:.01,process_id:1,feedback:{},odometry:{x_m:0,y_m:0,yaw_rad:0,distance_total_m:0}},trail:[],mine:false};
    f.context.mapAligned=true;
    f.evaluate(`window.TulayNavigation={frameMode:'map',savedMap:{id:'same'},byId:()=>({checked:true}),renderBackground(){},resetFrame(){},
      alignment(){return mapAligned?{x:3,y:1,yaw:Math.PI/2}:null},canOverlay(){return mapAligned},
      wheelToMap(x,y,yaw){if(!mapAligned)return null;return {x:y-1,y:3-x,yaw:yaw-Math.PI/2}},
      mapToWheel(x,y,yaw){if(!mapAligned)return null;return {x_m:3-y,y_m:1+x,yaw_rad:yaw+Math.PI/2}}};
      window.TulayH7={chooseGoal(p){window.selectedMapGoal=p},renderOverlay(){}};
      render(view);camera={x:-1,y:3,scale:100,follow:false,fitted:false};`);
    f.element('goalHeadingMode').value='fixed';f.element('goalYaw').value='0';await f.click('mapGoalToggle');
    await f.click('map','pointerdown',{clientX:350,clientY:301});await f.click('map','pointerup',{clientX:350,clientY:301});
    const selected=f.evaluate('window.selectedMapGoal');assert(selected);
    assert(Math.abs(selected.x_m+1)<1e-9);assert(Math.abs(selected.y_m-2.8)<1e-9);
    assert(Math.abs(selected.yaw_rad)<1e-9);
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    f.context.mapAligned=false;f.evaluate('window.TulayDriveMap.navigationChanged()');await flush();
    assert.equal(f.evaluate('active'),null);
    results.push('a map click keeps map coordinates and does not acquire the legacy wheel-odometry controller');
  }
  {
    const f=await fixture();f.delayAcquire();f.evaluate('startHeld("go_to_point","point",{target:{x_m:.2,y_m:0}})');await flush();
    const camera=f.evaluate('JSON.stringify(camera)');assert.equal(f.evaluate('window.TulayDriveMap.changeFrame(true)'),false);
    assert.equal(f.evaluate('JSON.stringify(camera)'),camera);f.emit('blur');f.finishAcquire();await flush();
    results.push('saved-map frame changes are refused while a motion lease is being acquired');
  }
  {
    const f=await fixture();f.evaluate('odomFresh=true;rawOdomObservedAt=performance.now();odomHistory=[{at:900,x_m:0,y_m:0,yaw_rad:179*Math.PI/180},{at:1000,x_m:2,y_m:4,yaw_rad:-179*Math.PI/180}]');
    const p=f.evaluate('window.TulayDriveMap.poseAt(950)');assert(Math.abs(p.x_m-1)<1e-9 && Math.abs(p.y_m-2)<1e-9);assert(Math.abs(Math.abs(p.yaw_rad)-Math.PI)<1e-9);
    assert.equal(f.evaluate('window.TulayDriveMap.poseAt(899)'),null);assert.equal(f.evaluate('window.TulayDriveMap.poseAt(1301)'),null);
    f.evaluate('odomHistory[0].at=500');assert.equal(f.evaluate('window.TulayDriveMap.poseAt(750)'),null);
    results.push('display alignment interpolates yaw across pi and rejects out-of-range timestamps or feedback gaps');
  }
  console.log(JSON.stringify({passed:results.length,checks:results,simulated_only:true},null,2));
})().catch(error=>{console.error(error);process.exitCode=1;});
