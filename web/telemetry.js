'use strict';
// Read-only telemetry transport. Control requests are never replayed here.
const SSE_FRAME_MAX_AGE_MS = 500;
const SSE_HTTP_FALLBACK_MS = 800;
const SSE_IDLE_TIMEOUT_MS = 1500;
const SSE_STALE_TIMEOUT_MS = 3000;
window.TulayTelemetry=class {
  constructor({request,snapshot,failure,metrics,since}) {
    Object.assign(this,{request,snapshot,failure,metrics,since});
    this.closed=false;this.busy=false;this.stream=null;this.epoch=0;
    this.nextPoll=0;this.nextStream=0;this.errors=0;this.reconnects=0;
    this.lastSnapshot=-Infinity;this.lastStream=-Infinity;this.lastStreamReceipt=-Infinity;
    this.lastReconnectReason=null;
    this.lastPing=-Infinity;this.clock=null;this.rtt=null;
  }
  configure(value) {
    this.enabled=value.metadata?.status_stream==='/api/v1/events' && typeof window.EventSource==='function';
    const t=value._transport;
    if(t)this.setClock(value,t.started,t.received);
  }
  setClock(value,started,received) {
    this.rtt=Math.max(0,received-started);
    this.lastPing=received;
    if(Number.isFinite(value.server_time_ms) && this.rtt<=500)
      this.clock={server:value.server_time_ms+this.rtt/2,local:received};
  }
  closeStream() {if(this.stream)this.stream.close();this.stream=null;}
  close() {this.closed=true;this.epoch++;this.closeStream();}
  failedStream(stream,reason) {
    if(this.stream!==stream)return;
    this.lastReconnectReason=reason;
    this.closeStream();this.reconnects++;this.nextStream=performance.now()+5000;
    if(performance.now()-this.lastSnapshot>700)this.failure();
    this.report();
  }
  startStream() {
    const stream=new window.EventSource('/api/v1/events?since='+this.since());
    this.stream=stream;this.opened=performance.now();
    this.lastStream=this.lastStreamReceipt=-Infinity;
    stream.addEventListener('status',event=>{
      if(this.closed || this.stream!==stream)return;
      let value;
      try {value=JSON.parse(event.data);} catch(_) {return;}
      if(!value?.status || !Number.isFinite(value.sent_at_ms))return;
      const now=performance.now();
      this.lastStreamReceipt=now;
      const age=this.clock.server+(now-this.clock.local)-value.sent_at_ms;
      if(!Number.isFinite(age) || age>SSE_FRAME_MAX_AGE_MS || age< -250)return;
      this.lastStream=this.lastSnapshot=now;this.errors=0;
      this.snapshot(value,now-Math.max(0,age));this.report();
    });
    stream.onerror=()=>this.failedStream(stream,'connection_error');
  }
  report() {
    const now=performance.now();
    const streaming=this.stream && now-this.lastStream<SSE_HTTP_FALLBACK_MS;
    this.metrics({mode:streaming?'SSE 持续推送':this.stream?'HTTP 补状态':'HTTP 轮询',
      rtt_ms:this.rtt,age_ms:Number.isFinite(this.lastSnapshot)?now-this.lastSnapshot:null,
      reconnects:this.reconnects,reconnect_reason:this.lastReconnectReason});
  }
  async tick() {
    if(this.closed)return;
    const now=performance.now();
    if(document.hidden)this.closeStream();
    if(this.stream){
      if(now-Math.max(this.opened,this.lastStreamReceipt)>=SSE_IDLE_TIMEOUT_MS)
        this.failedStream(this.stream,'stream_idle');
      else if(now-Math.max(this.opened,this.lastStream)>=SSE_STALE_TIMEOUT_MS)
        this.failedStream(this.stream,'frames_stale');
    }
    const healthy=this.stream && now-this.lastStream<SSE_HTTP_FALLBACK_MS;
    if(healthy && now-this.lastPing<15000){this.report();return;}
    if(!document.hidden && this.enabled && !this.stream && this.clock && now>=this.nextStream)this.startStream();
    if(this.busy || now<this.nextPoll){this.report();return;}
    this.busy=true;const epoch=this.epoch,started=performance.now();
    try {
      const value=await this.request(healthy?'/api/v1/health':'/api/status?since='+this.since());
      if(this.closed || this.epoch!==epoch)return;
      const received=performance.now();this.setClock(value,started,received);
      if(!healthy && this.lastStream<started){
        this.lastSnapshot=received;this.errors=0;this.snapshot(value,started);
      }
      this.nextPoll=received+(document.hidden?1000:100);
    } catch(error) {
      if(this.closed || this.epoch!==epoch)return;
      this.lastPing=performance.now();
      if(!healthy && this.lastStream<started){this.errors++;this.failure();}
      this.nextPoll=performance.now()+Math.min(1500,100*2**Math.min(this.errors,4));
    } finally {this.busy=false;this.report();}
  }
};
