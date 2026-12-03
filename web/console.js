'use strict';
// Console organization and read-only engineering information.
// [pack voltage in V, approximate SOC in %] for a nominal 51.2 V LiFePO4 pack.
// Renogy 48 V column: https://ca.renogy.com/blogs/general-solar/car-battery-voltage-chart
// The full resting point is 54.4 V; the charging endpoint is 58.4 V.
const LIFEPO4_PACK_SOC = [
  [40.0, 0], [48.0, 9], [50.0, 14], [51.2, 17], [51.6, 20],
  [52.0, 30], [52.4, 40], [52.8, 70], [53.2, 90], [53.6, 99],
  [54.4, 100]
];
const BATTERY_REFRESH_MS = 5000;
window.TulayConsole={
  view:'drive', metadata:null, healthBusy:false, lastHealthAt:-Infinity,
  lastBatteryDisplayAt:null,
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
  savedMapOverlayText(view=window.TulayDriveMap?.view?.()) {
    const nav=window.TulayNavigation;
    const alignment=view?.mapAlignment;
    if(alignment?.manual)return '手动显示对齐';
    const gateway=nav?.liveValue?.gateway;
    const previous=nav?.lastDisplayAlignment;
    const key=nav?.savedKey?.();
    const activeMap=gateway?.active_map;
    if(activeMap && (activeMap.map_id!==nav.savedMap.id || activeMap.map_revision!==nav.savedMap.revision))return '等待地图定位';
    if(alignment && !alignment.stale)return '定位叠加';
    const recent=key && previous?.key===key && previous.process===view?.process &&
      performance.now()-previous.at<1500;
    if(recent)return '定位叠加';
    if(gateway?.localization?.operator_confirmed && nav.savedMatches(nav.liveValue))return '定位同步中';
    return alignment?.stale?'定位同步中':'等待地图定位';
  },
  modeText() {
    if(this.view!=='drive')return {navigation:'地图与任务管理',diagnostics:'设备诊断',network:'网络设置',api:'API 接入'}[this.view];
    if(window.TulayNavigation?.savedMap)return '保存地图 · '+this.savedMapOverlayText();
    return typeof displayOrigin!=='undefined' && displayOrigin?'统一驾驶 · 本页原点':'统一驾驶 · 里程计 / 点云';
  },
  updateMotionBadge(status,fresh) {
    const pill=document.getElementById('statePill');
    const base=stateNames[status.state] || status.state;
    const locked=['FAULT','ESTOP','OFFLINE'].includes(status.state);
    const h7=window.TulayH7,gateway=h7?.gateway;
    const gatewayFresh=gateway?.available && performance.now()-h7.gatewayReceivedAt<1500;
    const jobId=gateway?.active_job;
    const job=h7?.jobView;
    const jobState=job?.job_id===jobId?job?.state:null;
    const phases={CANCELING:'导航正在取消',WAITING_OPERATOR:'导航等待人工继续',WAITING_TIME:'导航定时停留',SETTLING:'导航到点停车'};
    const protection=gateway?.safety;
    let label=base, warning=locked || !fresh;
    if(!locked && !fresh)label='底盘反馈延迟';
    else if(!locked && jobId && !gatewayFresh) {
      label='导航状态更新中';
      warning=true;
    } else if(!locked && jobId) {
      if(protection?.age_s<=0.75 && (protection.trajectory_blocked || protection.velocity_limiting?.hard_stop)) {
        label='导航保护停车';
        warning=true;
      } else if(phases[jobState]) {
        label=phases[jobState];
      } else if(gateway.execution_health?.ready===false) {
        label='导航输入异常';
        warning=true;
      } else {
        label='导航执行中';
      }
    }
    if(pill.textContent!==label)pill.textContent=label;
    pill.classList.toggle('bad',warning);
    pill.title='底盘：'+base+(status.reason?' · '+status.reason:'');
  },
  batteryPercentage(voltage) {
    if(!Number.isFinite(voltage) || voltage<=0)return null;
    if(voltage<=LIFEPO4_PACK_SOC[0][0])return 0;
    for(let i=1;i<LIFEPO4_PACK_SOC.length;i++){
      const [highV,highPct]=LIFEPO4_PACK_SOC[i];
      if(voltage<highV){
        const [lowV,lowPct]=LIFEPO4_PACK_SOC[i-1];
        const fraction=(voltage-lowV)/(highV-lowV);
        return Math.min(99,Math.round(lowPct+fraction*(highPct-lowPct)));
      }
    }
    return 100;
  },
  updateBattery(voltage,fresh) {
    const percentage=fresh?this.batteryPercentage(voltage):null;
    if(percentage===null){
      if(this.lastBatteryDisplayAt===null)return;
      this.lastBatteryDisplayAt=null;
    }else{
      const now=performance.now();
      if(this.lastBatteryDisplayAt!==null && now-this.lastBatteryDisplayAt<BATTERY_REFRESH_MS)return;
      this.lastBatteryDisplayAt=now;
    }
    const indicator=document.getElementById('batteryIndicator');
    const description=percentage===null?'电量未知：无有效的新鲜电压数据':
      '磷酸铁锂电量约 '+percentage+'%，母线电压 '+voltage.toFixed(2)+' V';
    document.getElementById('batteryPercent').textContent=percentage===null?'--%':percentage+'%';
    document.getElementById('batteryFill').style.width=(percentage ?? 0)+'%';
    indicator.dataset.level=percentage===null?'unknown':percentage<=10?'critical':percentage<=20?'low':'normal';
    indicator.setAttribute('aria-valuetext',description);
    if(percentage===null)indicator.removeAttribute?.('aria-valuenow');
    else indicator.setAttribute('aria-valuenow',String(percentage));
  },
  show(view) {
    if(!['drive','navigation','diagnostics','network','api'].includes(view))return;
    if(view!=='drive' && typeof active!=='undefined' && active && !active.target)stopHeld();
    this.view=view;
    if(view==='api')window.TulayApiGuide?.show();
    window.TulayDiagnostics?.show(view);
    const sharedTask=document.getElementById('taskPanel'),slot=document.getElementById(view==='navigation'?'navigationTaskSlot':'driveTaskSlot');
    if(sharedTask && slot && typeof slot.append==='function' && sharedTask.parentElement!==slot)slot.append(sharedTask);
    if(view==='navigation')document.getElementById('modeLabel').textContent='地图与任务管理';
    for(const panel of document.querySelectorAll('[data-workspace-panel]'))panel.classList.toggle('hidden',panel.dataset.workspacePanel!==view);
    for(const button of document.querySelectorAll('button[data-workspace-target]')) {
      const selected=button.dataset.workspaceTarget===view;button.classList.toggle('selected',selected);button.setAttribute('aria-selected',String(selected));
    }
    if(view==='drive')setTimeout(()=>resizeMap(),0);
    if(view==='network' && typeof refreshNetwork==='function')refreshNetwork(true);
    if(view==='diagnostics'){this.refreshHealth();window.TulayUltrasonic?.activate();}
    else window.TulayUltrasonic?.deactivate();
    if(view==='drive')window.TulayMapManager?.applyDriveSource();
    else window.TulayNavigation?.deactivate();
    if(view==='navigation')window.TulayMapManager?.activate();
    else window.TulayMapManager?.deactivate();
  },
  start(metadata) {
    this.metadata=metadata;
    document.getElementById('systemApiVersion').textContent=metadata.api_version || '未知';
    window.TulayDiagnostics?.show(this.view);
    document.getElementById('apiVersion').textContent=metadata.api_version || '兼容接口';
    if(this.view==='drive')window.TulayMapManager?.applyDriveSource();
    if(this.view==='navigation')window.TulayMapManager?.activate();
    if(this.view==='diagnostics')window.TulayUltrasonic?.activate();
  },
  update(status,mine) {
    document.getElementById('diagnosticState').textContent=stateNames[status.state] || status.state || '--';
    window.TulayDiagnostics?.feedback(status);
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
    if(!Number.isFinite(value.age_ms) || value.age_ms>1500)this.updateBattery(null,false);
    document.getElementById('transportMode').textContent=value.mode;
    document.getElementById('transportRtt').textContent=Number.isFinite(value.rtt_ms)?Math.round(value.rtt_ms)+' ms':'--';
    document.getElementById('transportAge').textContent=Number.isFinite(value.age_ms)?Math.round(value.age_ms)+' ms':'--';
    const reconnects=document.getElementById('transportReconnects');
    reconnects.textContent=String(value.reconnects);
    const reasons={connection_error:'推送连接出错',stream_idle:'持续没有收到推送',frames_stale:'持续没有新鲜状态帧'};
    reconnects.title=reasons[value.reconnect_reason] || '';
  }
};
window.TulayConsole.setup();

const viewerPanels = [...document.querySelectorAll('[data-viewer-panel]')].map(button => ({
  button, panel: document.getElementById(button.dataset.viewerPanel),
  position: null
}));
const viewerStage = document.querySelector('.drive-map-surface .map-container');
const viewerStack = [];

function raiseViewerPanel(item) {
  const index = viewerStack.indexOf(item);
  if (index !== -1) viewerStack.splice(index, 1);
  viewerStack.push(item);
  viewerStack.forEach(({panel}, i) => { panel.style.zIndex = String(i + 1); });
}

function placeViewerPanel(item, x, y) {
  const {panel} = item;
  const inset = 8;
  const limitX = Math.max(inset, viewerStage.clientWidth - panel.offsetWidth - inset);
  const limitY = Math.max(inset, viewerStage.clientHeight - panel.offsetHeight - inset);
  item.position = {x: Math.min(limitX, Math.max(inset, x)), y: Math.min(limitY, Math.max(inset, y))};
  panel.style.left = item.position.x + 'px';
  panel.style.top = item.position.y + 'px';
}

window.TulayConsole.showViewerPanel = function (id, {reveal = false} = {}) {
  const item = viewerPanels.find(({panel}) => panel.id === id);
  if (!item) return false;
  const {button, panel} = item;
  panel.hidden = false;
  button.setAttribute('aria-expanded', 'true');
  raiseViewerPanel(item);
  if (window.matchMedia('(min-width: 901px)').matches) {
    const slot = viewerStack.length - 1;
    const right = viewerStage.clientWidth - panel.offsetWidth - 12;
    const initial = slot % 2 === 0
      ? {x:right - 36 * slot, y:12 + 24 * slot}
      : {x:64 + 30 * (slot - 1), y:12 + 24 * (slot - 1)};
    const {x, y} = item.position ?? initial;
    placeViewerPanel(item, x, y);
  } else if (reveal) {
    panel.scrollIntoView({block:'nearest'});
  }
  return true;
};

window.TulayConsole.hideViewerPanel = function (id) {
  const item = viewerPanels.find(({panel}) => panel.id === id);
  if (!item) return false;
  if (id === 'viewerRemote') {
    if (typeof active !== 'undefined' && active) {
      toast('请先结束当前手动控制，再收起遥控面板');
      return false;
    }
    window.TulayDriveMap?.cancelManualPointSelection?.();
  }
  item.panel.hidden = true;
  item.button.setAttribute('aria-expanded', 'false');
  const index = viewerStack.indexOf(item);
  if (index !== -1) viewerStack.splice(index, 1);
  return true;
};

for (const item of viewerPanels) {
  const {button, panel} = item;
  button.addEventListener('click', () => {
    if (panel.hidden) window.TulayConsole.showViewerPanel(panel.id, {reveal:true});
    else window.TulayConsole.hideViewerPanel(panel.id);
  });
  panel.querySelector('[data-close-viewer-panel]').addEventListener('click', () => {
    if (window.TulayConsole.hideViewerPanel(panel.id)) button.focus();
  });
  panel.addEventListener('pointerdown', () => raiseViewerPanel(item));
  const handle = panel.querySelector('[data-panel-handle]');
  let drag = null;
  handle.addEventListener('pointerdown', event => {
    if (!window.matchMedia('(min-width: 901px)').matches || event.button !== 0 ||
        !event.isPrimary || event.target.closest('button')) return;
    drag = {id: event.pointerId, x: event.clientX - panel.offsetLeft, y: event.clientY - panel.offsetTop};
    handle.setPointerCapture(event.pointerId);
    event.preventDefault();
  });
  handle.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    placeViewerPanel(item, event.clientX - drag.x, event.clientY - drag.y);
  });
  handle.addEventListener('lostpointercapture', () => { drag = null; });
}

if (viewerStage) {
  const viewerResize = new ResizeObserver(() => {
    if (!viewerStage.clientWidth || !window.matchMedia('(min-width: 901px)').matches) return;
    for (const item of viewerPanels) {
      if (item.panel.hidden) continue;
      if (item.position) placeViewerPanel(item, item.position.x, item.position.y);
      else window.TulayConsole.showViewerPanel(item.panel.id);
    }
  });
  viewerResize.observe(viewerStage);
  for (const {panel} of viewerPanels) viewerResize.observe(panel);
}
