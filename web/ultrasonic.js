'use strict';
// A read-only view; control heartbeats and serial ownership are independent.
const ULTRASONIC_REFRESH_MS=250;
window.TulayUltrasonic={
  active:false, timer:null, epoch:0, inFlight:false,
  activate(){
    if(this.active)return;
    this.active=true;
    const epoch=++this.epoch;
    this.clear('正在读取');
    this.timer=setInterval(()=>this.poll(epoch),ULTRASONIC_REFRESH_MS);
    this.poll(epoch);
  },
  deactivate(){
    this.active=false;this.epoch++;clearInterval(this.timer);this.timer=null;
  },
  clear(message){
    const connection=document.getElementById('ultrasonicConnection');
    connection.textContent=message;connection.dataset.state='offline';
    for(const element of document.querySelectorAll('[data-ultrasonic]')){
      element.dataset.state='offline';element.querySelector('strong').textContent='--';
      element.querySelector('span').textContent=message;
    }
  },
  render(value){
    const connection=document.getElementById('ultrasonicConnection');
    connection.dataset.state=value.state || 'offline';
    connection.textContent=value.message || '采集状态未知';
    const rows=new Map((Array.isArray(value.sensors)?value.sensors:[]).map(row=>[row.id,row]));
    const labels={no_echo:'无回波',interference:'同频干扰',invalid:'无效数据',timeout:'通信超时',error:'回包异常',waiting:'等待数据',stale:'数据过期',offline:'暂不可用'};
    for(const element of document.querySelectorAll('[data-ultrasonic]')){
      const row=rows.get(element.dataset.ultrasonic) || {state:'offline'};
      const valid=row.state==='ok' && Number.isFinite(row.distance_cm_estimate) && row.distance_cm_estimate>0;
      element.dataset.state=valid?'ok':row.state || 'offline';
      element.querySelector('strong').textContent=valid?row.distance_cm_estimate.toFixed(1)+' cm':labels[row.state] || '暂不可用';
      element.querySelector('span').textContent=valid?'原始值 '+row.raw+' · 估算':(row.state==='stale'?'等待新数据':labels[row.state] || '等待新数据');
    }
  },
  async poll(epoch){
    if(!this.active || epoch!==this.epoch || this.inFlight)return;
    if(typeof authenticated==='undefined' || !authenticated || document.hidden){
      this.clear(document.hidden?'页面后台，暂停刷新':'等待登录');
      return;
    }
    this.inFlight=true;
    try{
      const value=await api('/api/v1/ultrasonic',null,{timeoutMs:1800,priority:'low',cache:'no-store'});
      if(this.active && epoch===this.epoch && authenticated && !document.hidden){
        this.render(value);
      }
    }catch(_){
      if(this.active && epoch===this.epoch && authenticated && !document.hidden){
        this.clear('超声波数据连接中断');
      }
    }finally{
      this.inFlight=false;
    }
  }
};
