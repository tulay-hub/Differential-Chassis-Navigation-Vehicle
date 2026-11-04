'use strict';
// Console organization and read-only engineering information.
window.TulayConsole={
  view:'drive', metadata:null, healthBusy:false, lastHealthAt:-Infinity,
  setup() {
    for(const button of document.querySelectorAll('[data-workspace-target]'))button.addEventListener('click',event=>{
      event.preventDefault();this.show(button.dataset.workspaceTarget);
    });
    document.getElementById('refreshHealth').addEventListener('click',()=>this.refreshHealth());
    const origin=window.location.origin;
    document.getElementById('apiOrigin').textContent=window.location.protocol==='file:'?'请通过小车网址登录':origin+'/api/v1';
  },
  show(view) {
    if(!['drive','diagnostics','network','api'].includes(view))return;
    if(view!=='drive' && typeof active!=='undefined' && active && !active.target)stopHeld();
    this.view=view;
    for(const panel of document.querySelectorAll('[data-workspace-panel]'))panel.classList.toggle('hidden',panel.dataset.workspacePanel!==view);
    for(const button of document.querySelectorAll('button[data-workspace-target]')) {
      const selected=button.dataset.workspaceTarget===view;button.classList.toggle('selected',selected);button.setAttribute('aria-selected',String(selected));
    }
    const titles={drive:['驾驶与任务','观察实时轨迹，操作遥控和多点路线。'],diagnostics:['设备诊断','查看底盘健康、数据新鲜度和导航接入条件。'],network:['网络设置','管理小车在不同网络中的访问地址。'],api:['API 接入','使用版本化接口连接自己的程序。']};
    document.getElementById('workspaceTitle').textContent=titles[view][0];document.getElementById('workspaceDescription').textContent=titles[view][1];
    if(view==='drive')setTimeout(()=>resizeMap(),0);
    if(view==='network' && typeof refreshNetwork==='function')refreshNetwork(true);
    if(view==='diagnostics')this.refreshHealth();
  },
  start(metadata) {
    this.metadata=metadata;
    document.getElementById('diagnosticCalibration').textContent=metadata.geometry?.geometry_ground_calibrated?'已确认落地标定':'待落地标定';
    document.getElementById('apiVersion').textContent=metadata.api_version || '兼容接口';
  },
  update(status,mine) {
    document.getElementById('diagnosticState').textContent=stateNames[status.state] || status.state || '--';
    document.getElementById('diagnosticFeedback').textContent=Number.isFinite(status.feedback_age_s)?Math.round(status.feedback_age_s*1000)+' ms':'无有效反馈';
    document.getElementById('diagnosticOwner').textContent=status.owner?(mine?'本网页':'其他控制来源'):'空闲';
    const voltage=status.feedback?.bus_voltage_V;
    document.getElementById('diagnosticVoltage').textContent=Number.isFinite(voltage)?voltage.toFixed(1)+' V':'查看驾驶页母线电压';
    document.getElementById('diagnosticReason').textContent=status.reason || '暂无状态原因';
    if(this.view==='diagnostics' && performance.now()-this.lastHealthAt>2000)this.refreshHealth();
  },
  async refreshHealth() {
    if(this.healthBusy || typeof authenticated==='undefined' || !authenticated)return;
    this.healthBusy=true;
    try {
      const value=await api('/api/v1/health',null,{timeoutMs:1800});
      const list=document.getElementById('diagnosticChecks');list.replaceChildren();
      for(const check of value.checks || []) {
        const row=document.createElement('div');row.className='diagnostic-check '+(check.ok?'check-ok':'check-warn');
        const label=document.createElement('span');label.textContent=check.label;
        const mark=document.createElement('b');mark.textContent=check.ok?'正常':'需检查';row.append(label,mark);list.append(row);
      }
      document.getElementById('diagnosticUpdated').textContent='检查时间 '+new Date().toLocaleTimeString();
    } catch(error) {
      document.getElementById('diagnosticChecks').textContent='健康检查暂不可用，请查看实时底盘状态。';
      document.getElementById('diagnosticUpdated').textContent='检查未完成：'+error.message;
    }
    finally {this.healthBusy=false;this.lastHealthAt=performance.now();}
  },
  connection(value) {
    document.getElementById('transportMode').textContent=value.mode;
    document.getElementById('transportRtt').textContent=Number.isFinite(value.rtt_ms)?Math.round(value.rtt_ms)+' ms':'--';
    document.getElementById('transportAge').textContent=Number.isFinite(value.age_ms)?Math.round(value.age_ms)+' ms':'--';
    document.getElementById('transportReconnects').textContent=String(value.reconnects);
  }
};
window.TulayConsole.setup();
