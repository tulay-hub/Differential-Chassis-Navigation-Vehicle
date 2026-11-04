'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
function fixture(){
 const nodes=new Map(),requests=[],timers=new Map();let timer=0;
 function element(id){
  if(!nodes.has(id)){
   const node={id,textContent:'',value:'',disabled:false,open:false,children:[],events:{},addEventListener(e,fn){(this.events[e] ||= []).push(fn)},append(...v){this.children.push(...v)},replaceChildren(){this.children=[]},showModal(){this.open=true},close(){this.open=false;(this.events.close||[]).forEach(fn=>fn())},click(){requests.push({stopButton:true})}};
   Object.defineProperty(node,'innerHTML',{set(){throw new Error('Unsafe HTML rendering')}});nodes.set(id,node);
  }return nodes.get(id);
 }
 const id='job-'+'a'.repeat(32),job={job_id:id,kind:'navigate',task_name:'巡检',state:'CANCELED',created_at:1,started_at:2,finished_at:3,reason:'[ERROR] <img src=x onerror=alert(1)> 网页监督超时',point_index:1,point_count:2,lap:1};
 async function api(url,data,options){
  requests.push({url,data});assert.equal(options.priority,'low');
  if(url.startsWith('/api/v1/navigation/runs?'))return {runs:[job],next_cursor:null};
  if(url==='/api/v1/navigation/log')return {text:'[ERROR] controller failed',source:'navigation.log',truncated:true};
  if(url==='/api/v1/navigation/runs/'+id)return {job,events:[{at_s:2,state:'WAITING_OPERATOR',point_index:1,reason:'等待人工继续'}]};
  throw new Error('unexpected '+url);
 }
 const context=vm.createContext({window:{TulayH7:{activeJob:null},TulayDriveMap:{motionActive:()=>false}},document:{getElementById:element,createElement:()=>element('generated-'+nodes.size),hidden:false},api,Date,Map,Number,Math,authenticated:true,setInterval(fn){timers.set(++timer,fn);return timer},clearInterval(id){timers.delete(id)}});
 vm.runInContext(fs.readFileSync('web/task_log.js','utf8'),context);
 return {context,log:context.window.TulayTaskLog,element,requests,timers,job};
}
(async()=>{
 const f=fixture();await f.log.open();assert(f.element('navigationLogDialog').open);
 assert(f.element('navRunSummary').textContent.includes('监督超时'));assert(f.element('navRunSummary').textContent.includes('<img'));
 assert(f.element('navRunEvents').children[0].textContent.includes('等待人工继续'));
 assert.equal(f.element('navRawLog').textContent,'[ERROR] controller failed');assert(f.requests.every(r=>r.data==null));
 f.log.close();assert(!f.element('navigationLogDialog').open);assert.equal(f.timers.size,0);
 let stopped=false;f.element('navigationLogDialog').events.keydown[0]({key:'ArrowUp',stopPropagation(){stopped=true}});assert(stopped);stopped=false;f.element('navigationLogDialog').events.keydown[0]({key:'W',stopPropagation(){stopped=true}});assert(stopped);
 const other='job-'+'b'.repeat(32),original=f.context.api;await f.log.open();let finish;
 f.context.api=async(url,data,options)=>{
  if(url==='/api/v1/navigation/runs/'+f.job.job_id)return new Promise(resolve=>finish=()=>resolve({job:{...f.job,reason:'旧响应'},events:[]}));
  if(url==='/api/v1/navigation/runs/'+other)return {job:{...f.job,job_id:other,reason:'新记录'},events:[]};
  return original(url,data,options);
 };
 const pending=f.log.refreshDetails();await new Promise(resolve=>setImmediate(resolve));f.log.selected=other;f.log.serial++;
 finish();await pending;await new Promise(resolve=>setImmediate(resolve));await new Promise(resolve=>setImmediate(resolve));
 assert(f.element('navRunSummary').textContent.includes('新记录'));assert(!f.element('navRunSummary').textContent.includes('旧响应'));f.log.close();
 console.log(JSON.stringify({passed:5,checks:['opening logs reads history and bounded raw log without motion writes','stop reasons and events are plain text including hostile markup','closing dialog clears background polling','dialog arrow keys do not control the chassis','late detail responses never overwrite a newly selected record'],simulated_only:true}));
})().catch(error=>{console.error(error);process.exitCode=1});
