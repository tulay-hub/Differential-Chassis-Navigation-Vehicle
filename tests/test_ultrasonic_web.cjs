'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('web/ultrasonic.js','utf8');
const connection={dataset:{},textContent:''};
const ids=['front','rear','left_front','left_rear','right_front','right_rear'];
const elements=ids.map(id=>({dataset:{ultrasonic:id},strong:{textContent:''},span:{textContent:''},
  querySelector(name){return this[name];}}));
const timers=new Map();
let lastTimer=0;
const requests=[];
const context={window:{},document:{hidden:false,getElementById:()=>connection,querySelectorAll:()=>elements},
  authenticated:true,api:path=>new Promise(resolve=>requests.push({path,resolve})),
  setInterval:(callback,period)=>{timers.set(++lastTimer,{callback,period});return lastTimer;},
  clearInterval:id=>timers.delete(id),Map,Number};
vm.createContext(context);vm.runInContext(source,context);
const panel=context.window.TulayUltrasonic;
panel.render({state:'online',message:'数据持续更新',sensors:[
  {id:'front',state:'ok',raw:500,distance_cm_estimate:50},
  {id:'rear',state:'no_echo',raw:65533,distance_cm_estimate:null},
  {id:'left_front',state:'stale',distance_cm_estimate:null}]});
assert.equal(elements[0].strong.textContent,'50.0 cm');
assert.match(elements[0].span.textContent,/原始值 500 · 估算/);
assert.equal(elements[1].strong.textContent,'无回波');
assert.equal(elements[2].strong.textContent,'数据过期');
assert.equal(elements[3].strong.textContent,'暂不可用');
panel.clear('超声波数据连接中断');
assert.ok(elements.every(row=>row.strong.textContent==='--'));
assert.equal(connection.textContent,'超声波数据连接中断');
console.log('ultrasonic web rendering: PASS');

async function testPolling(){
  panel.activate();
  const first=timers.get(panel.timer);
  assert.equal(first.period,250);
  assert.equal(requests.length,1);
  assert.equal(requests[0].path,'/api/v1/ultrasonic');
  await first.callback();
  assert.equal(requests.length,1,'a slow request skips the next refresh');

  panel.deactivate();
  assert.equal(timers.size,0);
  panel.activate();
  assert.equal(requests.length,1,'switching views does not overlap the outstanding request');
  requests[0].resolve({state:'online',message:'上一轮的响应'});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(connection.textContent,'正在读取');

  const next=timers.get(panel.timer);
  const pending=next.callback();
  assert.equal(requests.length,2);
  requests[1].resolve({state:'online',message:'数据持续更新'});
  await pending;
  assert.equal(connection.textContent,'数据持续更新');

  context.document.hidden=true;
  await next.callback();
  assert.equal(requests.length,2);
  assert.equal(connection.textContent,'页面后台，暂停刷新');
  context.document.hidden=false;
  context.authenticated=false;
  await next.callback();
  assert.equal(requests.length,2);
  context.authenticated=true;

  const resumed=next.callback();
  assert.equal(requests.length,3);
  requests[2].resolve({state:'online',message:'已恢复'});
  await resumed;
  assert.equal(connection.textContent,'已恢复');
  panel.deactivate();
  await next.callback();
  assert.equal(requests.length,3);
  assert.equal(timers.size,0);
  console.log('ultrasonic 250 ms polling: PASS');
}
module.exports=testPolling();
if(require.main===module){
  module.exports.catch(error=>{console.error(error);process.exitCode=1;});
}
