'use strict';
// Console organization and read-only engineering information.
window.TulayConsole={
  view:'drive', metadata:null, healthBusy:false, lastHealthAt:-Infinity,
  theme:'light',
  palettes:{
    dark:{grid:'#243140',axis:'#425970',label:'#8197ad',path:'#6687aa',route:'#e8b65f',routeFill:'#30291c',routeText:'#ffd89c',trail:'#c4b3e8',start:'#121c28',target:'#e8b65f',targetFill:'#e8b65f20',heading:'#f2c777',aura:'#2093ff15',wheel:'#7189a1',car:'#2093ff',carStroke:'#b0dcff',carArrow:'#e3f2ff'},
    light:{grid:'#e0e8f1',axis:'#a2b7ca',label:'#7e94a8',path:'#7798b6',route:'#b77f27',routeFill:'#fff8eb',routeText:'#8c591e',trail:'#ad9bd6',start:'#fff',target:'#c28b32',targetFill:'#c28b3220',heading:'#a56a16',aura:'#2093ff13',wheel:'#506980',car:'#1689e8',carStroke:'#fff',carArrow:'#d4ecff'}
  },
  setup() {
    let saved='light';
    try {saved=localStorage.getItem('tulay-console-theme') || 'light';} catch(_) {}
    this.setTheme(saved,{persist:false,redraw:false});
    document.getElementById('themeToggle').addEventListener('click',()=>this.setTheme(this.theme==='dark'?'light':'dark'));
    document.getElementById('sidebarAddress').textContent=window.location.host || 'norco.local:8080';
    for(const button of document.querySelectorAll('[data-workspace-target]'))button.addEventListener('click',event=>{
      event.preventDefault();this.show(button.dataset.workspaceTarget);
    });
    document.getElementById('refreshHealth').addEventListener('click',()=>this.refreshHealth());
    const origin=window.location.origin;
    document.getElementById('apiOrigin').textContent=window.location.protocol==='file:'?'请通过小车网址登录':origin+'/api/v1';
  },
  setTheme(theme,{persist=true,redraw=true}={}) {
    this.theme=theme==='dark'?'dark':'light';
    document.documentElement?.setAttribute('data-theme',this.theme);
    document.getElementById('themeToggleLabel').textContent=this.theme==='dark'?'浅色模式':'深色模式';
    const button=document.getElementById('themeToggle');
    button.title=this.theme==='dark'?'切换到浅色模式':'切换到深色模式';
    button.setAttribute?.('aria-pressed',String(this.theme==='light'));
    if(persist)try {localStorage.setItem('tulay-console-theme',this.theme);} catch(_) {}
    if(redraw && typeof drawMap==='function')drawMap();
    if(redraw)window.TulayNavigation?.draw();
    if(redraw)window.TulayMapManager?.draw();
  },
  mapPalette() {return this.palettes[this.theme];},
  modeText() {
    if(this.view!=='drive')return {navigation:'地图与任务管理',diagnostics:'设备诊断',network:'网络设置',api:'API 接入'}[this.view];
    if(window.TulayNavigation?.savedMap)return '保存地图 · '+(window.TulayNavigation.canOverlay?.()?(window.TulayNavigation.manualAlignment?'手动显示对齐':'定位叠加'):'等待地图定位');
    return typeof displayOrigin!=='undefined' && displayOrigin?'统一驾驶 · 本页原点':'统一驾驶 · 里程计 / 点云';
  },
  batteryPercentage(voltage) {
    if(!Number.isFinite(voltage) || voltage<=0)return null;
    return Math.max(0,Math.min(100,Math.round((voltage-40)/(58.4-40)*100)));
  },
  updateBattery(voltage,fresh) {
    const percentage=fresh?this.batteryPercentage(voltage):null;
    const indicator=document.getElementById('batteryIndicator');
    const description=percentage===null?'电量未知：无有效的新鲜电压数据':
      '电池电量（电压估算）'+percentage+'%，当前 '+voltage.toFixed(2)+' V';
    document.getElementById('batteryPercent').textContent=percentage===null?'--%':percentage+'%';
    document.getElementById('batteryFill').setAttribute('style','width:'+(percentage ?? 0)+'%');
    indicator.dataset.level=percentage===null?'unknown':percentage<=10?'critical':percentage<=20?'low':'normal';
    indicator.title=description+'；按40V=0%、58.4V=100%线性估算';
    indicator.setAttribute('aria-valuetext',description);
    if(percentage===null)indicator.removeAttribute?.('aria-valuenow');
    else indicator.setAttribute('aria-valuenow',String(percentage));
  },
  show(view) {
    if(!['drive','navigation','diagnostics','network','api'].includes(view))return;
    if(view!=='drive' && typeof active!=='undefined' && active && !active.target)stopHeld();
    this.view=view;
    const sharedTask=document.getElementById('taskPanel'),slot=document.getElementById(view==='navigation'?'navigationTaskSlot':'driveTaskSlot');
    if(sharedTask && slot && typeof slot.append==='function' && sharedTask.parentElement!==slot)slot.append(sharedTask);
    if(view==='navigation')document.getElementById('modeLabel').textContent='地图与任务管理';
    for(const panel of document.querySelectorAll('[data-workspace-panel]'))panel.classList.toggle('hidden',panel.dataset.workspacePanel!==view);
    for(const button of document.querySelectorAll('button[data-workspace-target]')) {
      const selected=button.dataset.workspaceTarget===view;button.classList.toggle('selected',selected);button.setAttribute('aria-selected',String(selected));
    }
    const titles={drive:['驾驶与任务','地图、遥控与导航任务集中操作。'],navigation:['地图与任务管理','编辑地图和导航任务，驾驶页同步更新。'],diagnostics:['设备诊断','查看底盘健康、数据新鲜度和导航接入条件。'],network:['网络设置','管理小车在不同网络中的访问地址。'],api:['API 接入','使用版本化接口连接自己的程序。']};
    document.getElementById('workspaceTitle').textContent=titles[view][0];document.getElementById('workspaceDescription').textContent=titles[view][1];
    if(view==='drive')setTimeout(()=>resizeMap(),0);
    if(view==='network' && typeof refreshNetwork==='function')refreshNetwork(true);
    if(view==='diagnostics')this.refreshHealth();
    if(view==='drive')window.TulayMapManager?.applyDriveSource();
    else window.TulayNavigation?.deactivate();
    if(view==='navigation')window.TulayMapManager?.activate();
    else window.TulayMapManager?.deactivate();
  },
  start(metadata) {
    this.metadata=metadata;
    document.getElementById('diagnosticCalibration').textContent=metadata.geometry?.geometry_ground_calibrated?'已确认落地标定':'待落地标定';
    document.getElementById('apiVersion').textContent=metadata.api_version || '兼容接口';
    if(this.view==='drive')window.TulayMapManager?.applyDriveSource();
    if(this.view==='navigation')window.TulayMapManager?.activate();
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
      window.TulayNavigation?.diagnostics(value.navigation?.live);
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
    if(!Number.isFinite(value.age_ms) || value.age_ms>1500)this.updateBattery(null,false);
    document.getElementById('transportMode').textContent=value.mode;
    document.getElementById('transportRtt').textContent=Number.isFinite(value.rtt_ms)?Math.round(value.rtt_ms)+' ms':'--';
    document.getElementById('transportAge').textContent=Number.isFinite(value.age_ms)?Math.round(value.age_ms)+' ms':'--';
    document.getElementById('transportReconnects').textContent=String(value.reconnects);
  }
};
window.TulayConsole.setup();
