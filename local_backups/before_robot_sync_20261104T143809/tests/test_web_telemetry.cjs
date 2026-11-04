'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let now=1000,requests=0,failures=0,received=[],streams=[],paths=[],hidden=false,failRequest=false;
class EventSource {
  constructor(url){this.url=url;this.handlers={};this.closed=false;streams.push(this);}
  addEventListener(name,handler){this.handlers[name]=handler;}
  close(){this.closed=true;}
  message(value){this.handlers.status({data:JSON.stringify(value)});}
}
const context=vm.createContext({window:{EventSource},document:{get hidden(){return hidden;}},performance:{now:()=>now},console});
vm.runInContext(fs.readFileSync('web/telemetry.js','utf8'),context);
const channel=new context.window.TulayTelemetry({
  request:async(path)=>{paths.push(path);requests++;if(failRequest)throw new Error('lost');return {server_time_ms:100000+now,status:{},trail:[]};},
  snapshot:(value,stamp)=>received.push({value,stamp}),failure:()=>failures++,metrics:()=>{},since:()=>9});
channel.configure({metadata:{status_stream:'/api/v1/events'},server_time_ms:101000,_transport:{started:1000,received:1000}});
(async()=>{
  await channel.tick();assert.equal(streams.length,1);assert.equal(requests,1);assert(streams[0].url.includes('trail_limit=128'));assert(paths[0].includes('trail_limit=128'));
  streams[0].message({sent_at_ms:101000,status:{},trail:[]});
  now+=100;await channel.tick();assert.equal(requests,1,'healthy SSE suppresses HTTP polling');
  now+=1000;streams[0].message({sent_at_ms:101000,status:{},trail:[]});
  assert(streams[0].closed,'buffered old message closes stream');assert.equal(received.length,2,'stale event is not rendered');
  await channel.tick();assert.equal(requests,2,'fallback snapshot after stale stream');
  const old=streams[0];old.message({sent_at_ms:100000+now,status:{},trail:[]});assert.equal(received.length,3,'old callbacks ignored');
  now+=5100;await channel.tick();assert.equal(streams.length,2);
  hidden=true;now+=1000;await channel.tick();assert(streams[1].closed,'background page releases stream slot');
  failRequest=true;now+=2000;await channel.tick();assert(failures>=2);const count=requests;
  now+=50;await channel.tick();assert.equal(requests,count,'failed polling backs off');
  channel.close();now+=5000;await channel.tick();assert.equal(requests,count,'closed session does not reconnect');
  console.log(JSON.stringify({passed:8,checks:['HTTP and SSE request bounded history pages','SSE suppresses polling','stale buffered events rejected','HTTP fallback',
    'old callbacks ignored','background closes stream','failure backoff','logout closes transport'],read_only:true}));
})().catch(error=>{console.error(error);process.exitCode=1;});
