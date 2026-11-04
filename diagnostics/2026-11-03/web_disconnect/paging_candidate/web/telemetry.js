'use strict';
// Read-only telemetry transport. Control requests are never replayed here.
window.TulayTelemetry=class {
  constructor({request,snapshot,failure,metrics,since}) {
    Object.assign(this,{request,snapshot,failure,metrics,since});
    this.closed=false;this.busy=false;this.stream=null;this.epoch=0;
    this.nextPoll=0;this.nextStream=0;this.errors=0;this.reconnects=0;
    this.lastSnapshot=-Infinity;this.lastStream=-Infinity;this.lastPing=-Infinity;this.clock=null;this.rtt=null;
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
  failedStream(stream) {
    if(this.stream!==stream)return;
    this.closeStream();this.reconnects++;this.nextStream=performance.now()+5000;
    if(performance.now()-this.lastSnapshot>700)this.failure();
    this.report();
  }
  startStream() {
    const stream=new window.EventSource('/api/v1/events?since='+this.since()+'&trail_limit=128');
    this.stream=stream;this.opened=performance.now();
    stream.addEventListener('status',event=>{
      if(this.closed || this.stream!==stream)return;
      try {
        const value=JSON.parse(event.data),now=performance.now();
        const age=this.clock.server+(now-this.clock.local)-value.sent_at_ms;
        if(!Number.isFinite(age) || age>500 || age< -250) {this.failedStream(stream);return;}
        this.lastStream=this.lastSnapshot=now;this.errors=0;
        this.snapshot(value,now-Math.max(0,age));this.report();
      } catch(_) {this.failedStream(stream);}
    });
    stream.onerror=()=>this.failedStream(stream);
  }
  report() {
    this.metrics({mode:this.stream && performance.now()-this.lastStream<800?'SSE 持续推送':'HTTP 轮询',
      rtt_ms:this.rtt,age_ms:Number.isFinite(this.lastSnapshot)?performance.now()-this.lastSnapshot:null,reconnects:this.reconnects});
  }
  async tick() {
    if(this.closed)return;
    const now=performance.now();
    if(document.hidden)this.closeStream();
    if(this.stream && now-this.opened>1500 && now-this.lastStream>800)this.failedStream(this.stream);
    const healthy=this.stream && now-this.lastStream<800;
    if(healthy && now-this.lastPing<15000){this.report();return;}
    if(!document.hidden && this.enabled && !this.stream && this.clock && now>=this.nextStream)this.startStream();
    if(this.busy || now<this.nextPoll){this.report();return;}
    this.busy=true;const epoch=this.epoch,started=performance.now();
    try {
      const value=await this.request(healthy?'/api/v1/health':'/api/status?since='+this.since()+'&trail_limit=128');
      if(this.closed || this.epoch!==epoch)return;
      const received=performance.now();this.setClock(value,started,received);
      if(!healthy){this.lastSnapshot=received;this.errors=0;this.snapshot(value,started);}
      this.nextPoll=received+(document.hidden?1000:100);
    } catch(error) {
      if(this.closed || this.epoch!==epoch)return;
      this.lastPing=performance.now();
      if(!healthy){this.errors++;this.failure();}
      this.nextPoll=performance.now()+Math.min(1500,100*2**Math.min(this.errors,4));
    } finally {this.busy=false;this.report();}
  }
};
