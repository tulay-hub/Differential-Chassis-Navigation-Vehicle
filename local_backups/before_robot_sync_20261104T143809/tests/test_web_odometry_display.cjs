'use strict';
// Execute the real frontend against a small DOM stub; no browser or robot is controlled.
const fs=require('node:fs'), vm=require('node:vm'), assert=require('node:assert/strict');
const path=require('node:path');
const root=path.resolve(__dirname,'..');
const html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
const source=['telemetry.js','console.js','app.js'].map(name=>fs.readFileSync(path.join(root,'web',name),'utf8')).join('\n');
const nodes=new Map();
const noop=()=>{};
function element(id) {
  if(!nodes.has(id))nodes.set(id,{id,textContent:'',disabled:false,dataset:{},listeners:{},
    classList:{add:noop,remove:noop,toggle:noop},
    setAttribute:noop,removeAttribute:noop,
    addEventListener(kind,fn){this.listeners[kind]=fn;},
    getBoundingClientRect(){return {width:700,height:562};},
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
console.log(JSON.stringify({passed:results.length,checks:results,network_requests:requests},null,2));
