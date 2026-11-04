'use strict';
const assert=require('node:assert/strict');
const {test}=require('node:test');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const base=path.resolve(__dirname,'../../integrations/web_console/web');
function context(){
  const elements=new Map(),clock={now:1000};
  const element=id=>{if(!elements.has(id))elements.set(id,{value:'',textContent:'',disabled:false,classList:{add(){},remove(){},toggle(){}},addEventListener(){}});return elements.get(id);};
  const c=vm.createContext({window:{},document:{getElementById:element},performance:{now:()=>clock.now},console,setTimeout(){},clearTimeout(){},toast(){}});
  for(const name of ['navigation','map_manager','h7_gateway_ui'])vm.runInContext(fs.readFileSync(path.join(base,name+'.js'),'utf8').replace('window.TulayNavigation.setup();','').replace('window.TulayMapManager.setup();','').replace('window.TulayH7.setup();',''),c);
  return {c,clock,element,n:c.window.TulayNavigation,m:c.window.TulayMapManager,h:c.window.TulayH7};
}
test('fresh alignment immediately recovers from repeated short display gaps',()=>{
  const {n,clock}=context();n.displayKey=()=> 'map:1';let fresh=true;
  n.alignment=()=>fresh?{x:1,y:2,yaw:.5}:null;const view={process:'same'};
  assert.equal(n.displayAlignment(view).stale,undefined);
  for(let i=0;i<5;i++){
    clock.now+=100;fresh=false;assert.equal(n.displayAlignment(view).stale,true);
    clock.now+=100;fresh=true;assert.equal(n.displayAlignment(view).stale,undefined);
  }
});
test('a stale drawing transform never becomes a control transform',()=>{
  const {n}=context();n.displayKey=()=> 'map:1';n.alignment=()=>({x:0,y:0,yaw:0});
  const view={process:'same'};n.displayAlignment(view);n.alignment=()=>null;
  assert.equal(n.displayAlignment(view).estimated,true);
  assert.equal(n.mapToWheel(0,0,0,{controlAlignment:null}),null);
  assert.equal(n.displayAlignment({process:'restarted'}),null);
});
test('confirmed localization label requires current matched map, fresh pose and live evidence',()=>{
  const {n,clock}=context();n.savedMap={id:'a',revision:1};n.savedMatches=()=>true;n.receivedAt=clock.now;
  n.liveValue={gateway:{available:true,readiness:{localization_converged:true},localization:{operator_confirmed:true}}};
  n.value={data_ready:true,pose:{frame_id:'map',age_s:.1}};
  assert.equal(n.confirmedLocalizationFresh(),true);
  clock.now+=600;assert.equal(n.confirmedLocalizationFresh(),false);
  clock.now-=600;n.liveValue.gateway.localization.operator_confirmed=false;assert.equal(n.confirmedLocalizationFresh(),false);
  n.liveValue.gateway.localization.operator_confirmed=true;n.savedMatches=()=>false;assert.equal(n.confirmedLocalizationFresh(),false);
});
test('none, fixed zero and fixed nonzero headings remain distinct',()=>{
  const {m,element}=context();element('goalHeadingMode').value='none';element('goalYaw').value='90';
  assert.equal(m.newPointYaw(),null);
  element('goalHeadingMode').value='fixed';element('goalYaw').value='0';assert.equal(m.newPointYaw(),0);
  element('goalYaw').value='90';assert.equal(m.newPointYaw(),Math.PI/2);
  element('goalYaw').value='';assert.throws(()=>m.newPointYaw(),/180/);
  element('goalYaw').value='181';assert.throws(()=>m.newPointYaw(),/180/);
});
test('waypoint edit form preserves null yaw rather than turning it into zero',()=>{
  const {m,element}=context();m.editable=()=>true;m.inside=()=>true;m.id=()=> 'point';
  element('waypointX').value='1';element('waypointY').value='2';element('waypointName').value='test';
  element('waypointHeadingMode').value='none';element('waypointYaw').value='';
  assert.equal(m.pointFromForm().yaw,null);
  element('waypointHeadingMode').value='fixed';element('waypointYaw').value='0';assert.equal(m.pointFromForm().yaw,0);
});
test('confirmation explains failed AMCL evidence instead of declaring ready',()=>{
  const {h}=context();const state={available:true,readiness:{map_loaded:true,inputs_ready:true},localization:{initialized:true,covariance_ok:false,stable:false,scan_alignment:{passes:false,ratio:.2}}};
  assert.match(h.confirmationReasons(state).join(' '),/尚未收敛/);
  assert.match(h.confirmationReasons(state).join(' '),/停车/);
  assert.match(h.confirmationReasons(state).join(' '),/20%/);
  state.localization={initialized:true,covariance_ok:true,stable:true,scan_alignment:{passes:true,ratio:.99}};
  assert.equal(h.confirmationReasons(state).length,0);
});
test('opening a saved map shows a stable next step, not an old-alignment warning',()=>{
  const {n}=context();n.savedMap={id:'map',revision:1};n.liveValue={gateway:{available:true,active_map:null,readiness:{map_loaded:false}}};
  for(const frame of [null,{stale:true},{stale:false},null]){
    const state=n.localizationNotice(frame);assert.equal(state.key,'map_open');assert.equal(state.tone,'info');assert.equal(state.hidden,false);assert.match(state.text,/开启 AMCL/);assert.doesNotMatch(state.text,/保留上次/);
  }
});
test('global search does not blink between display alignment states or enable confirmation',()=>{
  const {n,h,clock}=context();n.savedMap={id:'map',revision:1};n.receivedAt=clock.now;
  const g={available:true,active_map:{map_id:'map',map_revision:1},readiness:{map_loaded:true,inputs_ready:true},localization:{initialized:true,covariance_ok:false,stable:true,operator_confirmed:false,method:'global',scan_alignment:{passes:false,ratio:.24}}};
  n.liveValue={gateway:g};
  for(const frame of [null,{stale:true},{stale:false},null]){
    const state=n.localizationNotice(frame);assert.equal(state.key,'global_search');assert.equal(state.hidden,false);assert.equal(state.tone,'info');
  }
  assert(h.confirmationReasons(g).length>0);
});
test('matched but unconfirmed localization asks for human confirmation consistently',()=>{
  const {n,clock}=context();n.savedMap={id:'map',revision:1};n.receivedAt=clock.now;
  n.liveValue={gateway:{available:true,active_map:{map_id:'map',map_revision:1},readiness:{map_loaded:true,inputs_ready:true},localization:{initialized:true,covariance_ok:true,stable:true,operator_confirmed:false,scan_alignment:{passes:true}}}};
  assert.equal(n.localizationNotice({stale:true}).key,'confirmation');assert.equal(n.localizationNotice(null).key,'confirmation');
});
test('real missing inputs remain a warning regardless of display state',()=>{
  const {n,clock}=context();n.savedMap={id:'map',revision:1};n.receivedAt=clock.now;
  n.liveValue={gateway:{available:true,active_map:{map_id:'map',map_revision:1},readiness:{map_loaded:true,inputs_ready:false}}};
  assert.equal(n.localizationNotice(null).tone,'warning');assert.equal(n.localizationNotice(null).key,'inputs');
});
