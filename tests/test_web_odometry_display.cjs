'use strict';
// Execute the real frontend against a small DOM stub; no browser or robot is controlled.
const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const path=require('node:path');
const root=path.resolve(__dirname,'..');
const html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
const source=fs.readFileSync(path.join(root,'web/app.js'),'utf8');
const nodes=new Map();
const noop=()=>{};
function element(id) {
  if(!nodes.has(id))nodes.set(id,{id,textContent:'',disabled:false,dataset:{},listeners:{},
    classList:{add:noop,remove:noop,toggle:noop},
    addEventListener(kind,fn){this.listeners[kind]=fn;},setAttribute(){},
    getBoundingClientRect(){return {left:0,top:0,width:700,height:562};},setPointerCapture:noop,
    getContext(){return new Proxy({},{get:()=>noop});}});
  return nodes.get(id);
}
for(const match of html.matchAll(/id="([^"]+)"/g))element(match[1]);
for(const id of ['clearTrail','setOrigin','restoreOdom'])element(id).disabled=true;
let requests=0;
const context=vm.createContext({
  document:{getElementById:element,querySelectorAll:()=>[],addEventListener:noop,body:{classList:{add:noop}}},
  window:{location:{protocol:'file:'},devicePixelRatio:1,addEventListener:noop},
  ResizeObserver:class {observe(){}},performance:{now:()=>0},setTimeout:noop,clearTimeout:noop,
  fetch(){requests++;throw new Error('Display operation attempted a network request');},console
});
vm.runInContext(source,context);
const evaluate=code=>vm.runInContext(code,context);
const click=id=>element(id).listeners.click();
function sample({x=2,y=3,yaw=Math.PI/2,distance=10,pid=1,sequence=1,reset=false,fresh=true,trail}={}) {
  const value={status:{process_id:pid,state:'DISABLED',owner:null,allow_motion:true,
    feedback_age_s:fresh?0.01:1,web_age_s:0.01,feedback:{},
    odometry:{x_m:x,y_m:y,yaw_rad:yaw,distance_total_m:distance,linear_mps:0,angular_radps:0}},
    trail:trail || [[sequence,x,y,yaw]],trail_reset:reset,mine:false};
  context.value=value;evaluate('render(value)');return value;
}
const near=(actual,wanted)=>assert(Math.abs(actual-wanted)<1e-9,`${actual} != ${wanted}`);
const results=[];

assert(element('setOrigin').disabled);assert.equal(requests,0);
results.push('local preview cannot set a real origin');
const original=sample();const originalText=JSON.stringify(original);
click('setOrigin');
assert.equal(element('xValue').textContent,'0.000 m');
assert.equal(element('yValue').textContent,'0.000 m');
assert.equal(element('yawValue').textContent,'0.0 °');
assert.equal(element('distanceValue').textContent,'0.000 m');
assert.equal(JSON.stringify(original),originalText);
results.push('setting origin zeros display without changing raw feedback');

sample({y:4,distance:11,sequence:2});
near(evaluate('pose.x'),1);near(evaluate('pose.y'),0);near(evaluate('pose.yaw'),0);
assert.equal(element('distanceValue').textContent,'1.000 m');
evaluate('camera.fitted=true;fitTrail()');near(evaluate('camera.x'),1);near(evaluate('camera.y'),0);
results.push('90 degree origin transforms both motion and map fitting correctly');

click('clearTrail');
near(evaluate('pose.x'),1);assert.equal(element('distanceValue').textContent,'0.000 m');
assert.equal(evaluate('points.length'),0);
sample({y:5,distance:12,sequence:3,reset:true,trail:[[1,2,3,0],[2,2,4,0],[3,2,5,0]]});
assert.equal(evaluate('points.length'),1);assert.equal(evaluate('points[0][0]'),3);
results.push('clear preserves coordinates and old trail does not return on replay');

click('restoreOdom');
near(evaluate('pose.x'),2);near(evaluate('pose.y'),5);near(evaluate('pose.yaw'),Math.PI/2);
assert.equal(element('distanceValue').textContent,'12.000 m');
assert.equal(evaluate('points.length'),1);
results.push('restore recovers original pose and distance without resurrecting cleared trail');

click('setOrigin');
sample({x:8,y:9,distance:0,pid:2,sequence:4});
near(evaluate('pose.x'),8);near(evaluate('pose.y'),9);
assert.equal(evaluate('displayOrigin'),null);assert.equal(element('distanceValue').textContent,'0.000 m');
click('clearTrail');assert.equal(element('distanceLabel').textContent,'清空后累计距离');
assert.equal(element('restoreOdom').disabled,false);
results.push('chassis restart discards stale offsets and zero-distance clear is represented correctly');

sample({x:8,y:10,pid:2,sequence:1,reset:true});
assert.equal(evaluate('points.length'),1);assert.equal(evaluate('sequence'),1);
results.push('web stream sequence restart resumes fresh trail');

click('restoreOdom');sample({pid:2,sequence:2,fresh:false});
assert(element('setOrigin').disabled);click('setOrigin');assert.equal(evaluate('displayOrigin'),null);
assert.equal(requests,0);
results.push('stale feedback cannot define origin and every display action sends zero requests');
// The same world point must be picked in all four display orientations.
evaluate('camera={x:2,y:3,scale:100,follow:false,fitted:false}');
for(const [turn,x,y] of [[0,450,81],[1,550,381],[2,250,481],[3,150,181]]) {
  assert.equal(evaluate('mapQuarterTurns'),turn);
  const p=evaluate('displayPointFromCanvas('+x+','+y+')');
  near(p.x,3);near(p.y,5);
  click('rotateDriveMap');
}
assert.equal(evaluate('mapQuarterTurns'),0);
click('rotateDriveMap');
element('map').listeners.pointerdown({button:0,clientX:350,clientY:281,pointerId:1});
element('map').listeners.pointermove({clientX:450,clientY:281});
near(evaluate('camera.x'),2);near(evaluate('camera.y'),2);
element('map').listeners.pointercancel();
evaluate('window.TulayDriveMap.fitDisplayPoints([[0,0],[10,1]])');
near(evaluate('camera.scale'),50.2);
assert.equal(requests,0);
results.push('quarter turns preserve click coordinates, drag direction and rotated fitting without network requests');
evaluate(`
  window.TulayNavigation = {
    frameMode:'map', trailMapKey:()=> 'map:1',
    confirmedLocalizationFresh:()=>true,
    value:{pose:{x_m:2,y_m:3,yaw_rad:0.2}}
  };
  recordLocalizedPose('map:1',{x_m:0,y_m:0},100);
  recordLocalizedPose('map:1',{x_m:0.05,y_m:0},300);
  recordLocalizedPose('map:1',{x_m:0.08,y_m:0},300);
  recordLocalizedPose('map:1',{x_m:0.8,y_m:0},500);
  recordLocalizedPose(null,null,null);
  recordLocalizedPose('map:1',{x_m:0.82,y_m:0},700);
  recordLocalizedPose('map:1',{x_m:0.90,y_m:0},2500);
`);
assert.equal(evaluate('JSON.stringify(displayedTrail().map(p=>[p.x,p.start]))'),'[[0,true],[0.05,false],[0.8,true],[0.82,false],[0.9,true]]');
near(evaluate('driveDisplayPose({}).x'),2);
// A correction moves the latest estimated pose, never the already sampled path.
const pastMapTrail=evaluate('JSON.stringify(displayedTrail())');
evaluate(`
  window.TulayNavigation.value.pose={x_m:2,y_m:5,yaw_rad:0.2};
  window.TulayNavigation.lastDisplayAlignment={frame:{x:0,y:2,yaw:0}};
`);
near(evaluate('driveDisplayPose({}).y'),5);
assert.equal(evaluate('JSON.stringify(displayedTrail())'),pastMapTrail);
assert.equal(evaluate("window.TulayNavigation.trailMapKey=()=> 'map:2';displayedTrail().length"),0);
evaluate("recordLocalizedPose('map:2',{x_m:3,y_m:2},900)");
assert.equal(evaluate('displayedTrail().length'),1);
near(evaluate('displayedTrail()[0].x'),3);
evaluate('clearLocalizedTrail()');
assert.equal(evaluate('displayedTrail().length'),0);
evaluate(`
  window.TulayNavigation.displayKey=()=> 'map:2';
  animatedDrivePose=null;
  animateDrivePose({x:0,y:0,yaw:Math.PI-.1},100);
  animateDrivePose({x:.1,y:0,yaw:-Math.PI+.1},150);
`);
assert(evaluate('animatedDrivePose.x>0 && animatedDrivePose.x<.1'));
assert(evaluate('animatedDrivePose.yaw>Math.PI-.1 && animatedDrivePose.yaw<Math.PI+.1'));
near(evaluate('animateDrivePose({x:1,y:0,yaw:0},180).x'),1);
evaluate("window.TulayNavigation.displayKey=()=> 'map:3'");
near(evaluate('animateDrivePose({x:1.1,y:0,yaw:0},200).x'),1.1);
results.push('car marker interpolates short motion and yaw, snapping only on large jumps or map changes');
assert.equal(requests,0);
results.push('map trail holds sampled localized positions, breaks at pose jumps or gaps, and resets on map change');
console.log(JSON.stringify({passed:results.length,checks:results,network_requests:requests},null,2));
