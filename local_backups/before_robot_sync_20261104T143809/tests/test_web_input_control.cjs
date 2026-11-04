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
  let sequenceMode=false,holdFirstManual=false,holdAllManual=false,finishFirstManual=null,recoveryEpoch=0;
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
  const modes=['hold','timed','point'].map(mode=>Object.assign(element('mode-'+mode),{dataset:{controlMode:mode}}));
  const presets=['l','m','h'].map(preset=>Object.assign(element('preset-'+preset),{dataset:{preset}}));
  const response=(value,ok=true,status=ok?200:401)=>({ok,status,json:async()=>value});
  async function fetch(url,init={}) {
    const body=init.body?JSON.parse(init.body):{};
    requests.push({url,body});
    if(url==='/api/session')return response({error:'login required'},false);
    if(url==='/api/control/acquire') {
      if(body.recovery_epoch!==undefined && body.recovery_epoch!==recoveryEpoch)return response({error:'明确停车，请重新操作'},false,400);
      if(server.state==='STOPPING' && !(body.manual_sequence && !body.duration_s && server.manual_resume_allowed))return response({waiting:true,status:{...server}});
      plannedRoute=body.route || null;plannedLoops=body.loops ?? 1;
      sequenceMode=body.manual_sequence===true;
      lease='lease-'+(++nextLease);
      const grant={lease,token:'token-'+(++token),goal_token:'mock-goal',recovery_epoch:recoveryEpoch};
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
      if(body.lease!==lease)return response({error:'控制许可已失效',code:'manual_lease_expired'},false,400);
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
    expireManual(){lease=null;server={...server,state:'STOPPING',owner:null,manual_resume_allowed:true};},
    expireWithCachedOwner(){lease=null;server={...server,state:'RUNNING',owner:'mock-web'};},
    explicitOtherStop(){lease=null;recoveryEpoch++;server={...server,state:'STOPPING',owner:null,manual_resume_allowed:false};},
    delayFirstManual(){holdFirstManual=true;},finishFirstManual(){finishFirstManual();},delayAllManual(){holdAllManual=true;}};
}

(async()=>{
  const results=[];
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true');
    f.emit('keydown',{key:'ArrowUp'});await flush();
    f.emit('keydown',{key:'ArrowLeft'});assert.equal(f.commands().at(-1).body.action,'arc_left');
    f.emit('keyup',{key:'ArrowLeft'});assert.equal(f.commands().at(-1).body.action,'forward');
    assert.equal(f.requests.filter(r=>r.url==='/api/control/acquire').length,1);
    f.emit('keyup',{key:'ArrowUp'});await flush();
    results.push('turn press and release send their latest direction immediately without waiting for the 80ms pump');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true');f.delayAllManual();
    f.emit('keydown',{key:'ArrowUp'});f.emit('keydown',{key:'ArrowLeft'});await flush();await f.advance(240);
    assert.equal(f.commands().length,4);
    f.emit('keyup',{key:'ArrowLeft'});assert.equal(f.commands().length,5);
    assert.equal(f.commands().at(-1).body.action,'forward');assert.equal(f.commands().at(-1).body.sequence,4);
    f.emit('keyup',{key:'ArrowUp'});await flush();await f.advance(1300);
    assert.equal(f.commands().length,5);assert.equal(f.evaluate('active'),null);
    results.push('turn release has one bounded urgent slot even when four normal replies are delayed');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true');
    f.emit('keydown',{key:'w'});await flush();f.expireWithCachedOwner();
    f.evaluate('updateReadiness({...latestControl.status,state:"RUNNING",owner:"mock-web"},false)');
    assert(f.evaluate('active'));await f.advance(80);await flush();assert.equal(f.evaluate('active.phase'),'running');
    f.evaluate('updateReadiness({...latestControl.status,owner:"another-controller"},false)');
    assert.equal(f.evaluate('active'),null);
    results.push('expired lease cached owner remains recognized as this held input; a different owner cancels it');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true');
    f.emit('keydown',{key:'w'});await flush();const old=f.evaluate('active.lease');
    f.expireManual();await f.advance(80);await flush();
    assert(f.evaluate('active'));assert.notEqual(f.evaluate('active.lease'),old);
    const recovery=f.requests.filter(r=>r.url==='/api/control/acquire').at(-1).body;
    assert.equal(recovery.recover_lease,old);assert.equal(recovery.recovery_epoch,0);
    assert.equal(f.requests.filter(r=>r.url==='/api/control/release').length,0);
    f.emit('keyup',{key:'w'});await flush();assert.equal(f.evaluate('active'),null);
    results.push('grant recovery capability survives missing cached metadata and swaps leases without a release round trip');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true');
    f.emit('keydown',{key:'w'});await flush();f.explicitOtherStop();f.readiness('STOPPING');
    await f.advance(80);await flush();assert.equal(f.evaluate('active'),null);
    const count=f.commands().length;await f.advance(300);assert.equal(f.commands().length,count);
    results.push('another page explicit stop rejects recovery even while a key remains held');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true;metadata.manual_hold_recovery_supported=true');
    f.emit('keydown',{key:'w'});await flush();
    for(const status of ['STOPPING','DISABLED']){
      f.readiness(status);assert(f.evaluate('active'));await f.advance(80);
      assert.equal(f.evaluate('active.phase'),'running');
    }
    assert.equal(f.requests.filter(r=>r.url==='/api/control/acquire').length,1);
    assert.equal(f.requests.filter(r=>r.url==='/api/control/release').length,0);
    f.emit('keyup',{key:'w'});await flush();assert.equal(f.evaluate('active'),null);
    results.push('transient STOPPING/DISABLED snapshots preserve held commands without lease churn or re-press');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true;metadata.manual_hold_recovery_supported=true');
    await f.click('drive-forward','pointerdown');const count=f.commands().length;
    f.evaluate('statusRefreshFailed()');assert(f.evaluate('active'));
    await f.advance(80);assert(f.commands().length>count);
    await f.click('drive-forward','pointercancel');const stopped=f.commands().length;
    await f.advance(300);assert.equal(f.evaluate('active'),null);assert.equal(f.commands().length,stopped);
    results.push('healthy pointer control survives display failure and pointer cancellation still stops');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true;metadata.manual_hold_recovery_supported=true');
    f.emit('keydown',{key:'w'});await flush();f.delayAllManual();await f.advance(600);
    f.evaluate('statusRefreshFailed()');assert.equal(f.evaluate('active'),null);
    results.push('display failure cannot conceal stale manual command replies');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true;metadata.manual_hold_recovery_supported=true');
    f.delayFirstManual();f.emit('keydown',{key:'w'});await flush();await f.advance(80);
    f.expireManual();await f.advance(80);await flush();await flush();
    assert.equal(f.requests.filter(r=>r.url==='/api/control/acquire').length,2);
    assert.equal(f.evaluate('active.phase'),'running');assert.equal(f.commands().at(-1).body.action,'forward');
    const newLease=f.evaluate('active.lease');f.finishFirstManual();await flush();
    assert.equal(f.evaluate('active.lease'),newLease);
    f.emit('keyup',{key:'w'});await flush();const count=f.commands().length;await f.advance(300);
    assert.equal(f.evaluate('active'),null);assert.equal(f.commands().length,count);
    results.push('held input reacquires an expired lease during soft stopping; late old replies and key release cannot restart it');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true;metadata.manual_hold_recovery_supported=true');
    f.emit('keydown',{key:'w'});await flush();f.expireManual();f.delayAcquire();await f.advance(80);
    f.emit('keyup',{key:'w'});const count=f.commands().length;f.finishAcquire();await flush();await f.advance(300);
    assert.equal(f.evaluate('active'),null);assert.equal(f.commands().length,count);
    results.push('releasing during lease recovery discards a delayed new grant without motion');
  }
  {
    const f=await fixture();f.evaluate('metadata.manual_sequence_supported=true;metadata.manual_hold_recovery_supported=true');
    f.emit('keydown',{key:'w'});await flush();f.expireManual();f.readiness('STOPPING');await f.advance(80);await flush();
    assert.equal(f.evaluate('active.phase'),'running');
    f.readiness('ESTOP');assert.equal(f.evaluate('active'),null);const count=f.commands().length;
    await f.advance(300);assert.equal(f.commands().length,count);
    results.push('soft-stop telemetry allows held recovery while ESTOP clears the held input');
  }
  {
    const f=await fixture();f.evaluate('rawOdom={x_m:0,y_m:0,yaw_rad:0,distance_total_m:0};odomFresh=true;rawOdomObservedAt=performance.now();camera={x:0,y:0,scale:100,follow:false,fitted:false}');
    f.element('manualPointHeadingMode').value='none';f.element('manualPointSupervisionSeconds').value='7';await f.click('mode-point');
    await f.click('map','pointerdown',{clientX:370,clientY:281});await f.click('map','pointerup',{clientX:370,clientY:281});
    assert(!f.requests.some(r=>r.url==='/api/control/acquire'));await f.click('manualPointToggle');
    await f.click('map','pointerdown',{clientX:370,clientY:281});await f.click('map','pointerup',{clientX:370,clientY:281});await flush();
    const acquire=f.requests.find(r=>r.url==='/api/control/acquire');assert(acquire);assert(Math.abs(acquire.body.target.x_m-.2)<1e-9);assert(!('yaw_rad' in acquire.body.target));assert.equal(acquire.body.supervision_timeout_s,7);
    assert(f.requests.some(r=>r.url==='/api/control/point_start'));await f.click('manualPointStop');assert.equal(f.evaluate('active'),null);
    results.push('manual point mode requires explicit arming, sends a position-only encoder target with its own supervision and stops explicitly');
  }
  {
    const f=await fixture();f.evaluate('rawOdom={x_m:0,y_m:0,yaw_rad:0,distance_total_m:0};odomFresh=true;rawOdomObservedAt=performance.now();camera={x:0,y:0,scale:100,follow:false,fitted:false};window.TulayNavigation={frameMode:"map",savedMap:{id:"old"},mapToWheel(){throw new Error("manual mode must not convert map coordinates")},canOverlay(){return false},showEncoderView(){window.TulayDriveMap.changeFrame(false);this.frameMode="odom";this.savedMap=null;return true}}');
    f.element('manualPointSupervisionSeconds').value='5';f.element('manualPointHeadingMode').value='none';await f.click('mode-point');await f.click('manualPointToggle');
    await f.click('map','pointerdown',{clientX:370,clientY:281});await f.click('map','pointerup',{clientX:370,clientY:281});
    assert(f.requests.some(r=>r.url==='/api/control/acquire'));assert.equal(f.evaluate('window.TulayNavigation.frameMode'),'odom');
    assert(!f.requests.some(r=>r.url.includes('localization') || r.url.includes('navigation/goals')));
    results.push('manual point switches an unaligned saved map to encoder coordinates and runs without localization or Nav2');
  }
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
    const before=f.evaluate('JSON.stringify({settings,pose,camera,sequence})');
    assert.equal(f.evaluate('window.TulayConsole.theme'),'light');
    await f.click('themeToggle');assert.equal(f.evaluate('window.TulayConsole.theme'),'dark');
    await f.click('themeToggle');assert.equal(f.evaluate('window.TulayConsole.theme'),'light');
    assert.equal(f.evaluate('JSON.stringify({settings,pose,camera,sequence})'),before);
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
    f.evaluate('window.TulayNavigation={savedMap:{id:"offline"},byId:()=>({checked:true}),renderBackground(){}};rawOdom={...latestControl.status.odometry};mapSelect=true;paintOdometry()');
    await f.click('map','pointerdown',{clientX:370,clientY:281});await f.click('map','pointerup',{clientX:370,clientY:281});
    f.evaluate('startHeld("go_to_point","point",{target:{x_m:.2,y_m:0}})');await flush();
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    assert(f.element('setOrigin').disabled);
    results.push('unassociated maps cannot trigger the legacy point controller or alter the display origin');
  }
  {
    const f=await fixture();f.context.view={status:{state:'DISABLED',owner:null,allow_motion:true,
      feedback_age_s:.01,web_age_s:.01,process_id:1,feedback:{},odometry:{x_m:0,y_m:0,yaw_rad:0,distance_total_m:0}},trail:[],mine:false};
    f.context.mapAligned=true;
    f.evaluate(`window.TulayNavigation={frameMode:'map',savedMap:{id:'same'},byId:()=>({checked:true}),renderBackground(){},resetFrame(){},
      alignment(){return mapAligned?{x:3,y:1,yaw:Math.PI/2}:null},canOverlay(){return mapAligned},
      wheelToMap(x,y,yaw){if(!mapAligned)return null;return {x:y-1,y:3-x,yaw:yaw-Math.PI/2}},
      mapToWheel(x,y,yaw){if(!mapAligned)return null;return {x_m:3-y,y_m:1+x,yaw_rad:yaw+Math.PI/2}}};
      window.TulayH7={renderOverlay(){}};window.TulayMapManager={picking:false,editable(){return true},mapOnDrive(){return true},refreshControls(){},setPicking(v){this.picking=v},newPointYaw(){return 0},addDrivePoint(p){window.selectedMapGoal=p}};
      render(view);camera={x:-1,y:3,scale:100,follow:false,fitted:false};`);
    f.element('goalHeadingMode').value='fixed';f.element('goalYaw').value='0';await f.click('mapGoalToggle');
    await f.click('map','pointerdown',{clientX:350,clientY:301});await f.click('map','pointerup',{clientX:350,clientY:301});
    const selected=f.evaluate('window.selectedMapGoal');assert(selected);
    assert(Math.abs(selected.x_m+1)<1e-9);assert(Math.abs(selected.y_m-2.8)<1e-9);
    assert(Math.abs(selected.yaw_rad)<1e-9);
    assert.equal(f.requests.filter(r=>r.url.startsWith('/api/control/')).length,0);
    f.context.mapAligned=false;f.evaluate('window.TulayDriveMap.navigationChanged()');await flush();
    assert.equal(f.evaluate('active'),null);
    results.push('a map click edits the navigation task in map coordinates without acquiring motion');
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
