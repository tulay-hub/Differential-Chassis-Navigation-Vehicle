'use strict';
// Execute the production paint scheduler under bursty status + lidar events.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('web/app.js','utf8');
const start=source.indexOf('let mapDrawPending='),end=source.indexOf('function paintMap()',start);
assert(start>0 && end>start);
let now=1000,draws=0;const frames=[],timers=[];
const context=vm.createContext({performance:{now:()=>now},paintMap:()=>draws++,requestAnimationFrame:fn=>frames.push(fn),
  setTimeout:(fn,ms)=>timers.push({fn,ms})});
vm.runInContext(source.slice(start,end),context);
for(let i=0;i<100;i++)context.drawMap();
assert.equal(frames.length,1);assert.equal(draws,0);frames.shift()();assert.equal(draws,1);
now+=10;for(let i=0;i<100;i++)context.drawMap();assert.equal(timers.length,1);assert.equal(timers[0].ms,40);
now+=40;timers.shift().fn();frames.shift()();assert.equal(draws,2);
now+=60;context.drawMap();frames.shift()();assert.equal(draws,3);
console.log(JSON.stringify({passed:3,checks:['bursts share one animation frame','continuous updates are capped at 20fps','new frames paint the latest state'],simulated_only:true},null,2));
