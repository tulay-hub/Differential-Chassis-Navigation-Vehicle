'use strict';
const localPreview = window.location.protocol === 'file:';
const byId = (id) => document.getElementById(id);
let csrf = '', metadata = null, authenticated = false, active = null, sequence = 0, baseProcess = null;
let settings = {linear_mps:0.03, angular_radps:0.12, linear_accel_mps2:0.12, angular_accel_radps2:0.4};
let points = [], pose = null, canControl = false, toastTimer = null;
let localizedTrail = [], localizedTrailKey = null, previousLocalizedPose = null;
let animatedDrivePose = null;
const MAP_TRAIL_MAX_GAP_MS = 1500;
let rawOdom = null, displayOrigin = null, distanceOffset = 0, distanceCleared = false, trailFloor = 0, odomFresh = false;
let odomHistory=[],rawOdomObservedAt=-Infinity,liveCamera=null;
let camera = {x:0,y:0,scale:95,follow:true,fitted:false}, dragging = null;
let mapQuarterTurns = 0;
const driveButtons = [...document.querySelectorAll('[data-drive]')];
const keyActions = {w:'forward',s:'backward',a:'spin_left',d:'spin_right',q:'arc_left',e:'arc_right',
  arrowup:'forward',arrowdown:'backward',arrowleft:'spin_left',arrowright:'spin_right'};
let latestControl=null, latestControlAt=-Infinity, acquireChain=Promise.resolve(), pendingRelease=Promise.resolve();
let controlMode='hold', mapSelect=false, selectedTarget=null;
const heldKeys=new Map();
let pointSelectionSerial=0;
let gridSnap=false, selectedPath=null;
let taskSupervisionSeconds=5, pollFailures=0, firstPollErrorAt=null, lastStatusReplyAt=-Infinity;
let networkTimer=null, networkBusy=false, networkFormLoaded=false, networkAccessDirty=false;
let statusChannel=null;
const stateNames = {DISABLED:'待命 · 未使能',RUNNING:'运行中',STOPPING:'停车确认中',FAULT:'故障锁定',ESTOP:'软件急停锁定',OFFLINE:'底盘离线'};
const number = (value, digits=2) => value === null || value === undefined || !Number.isFinite(Number(value)) ? '--' : Number(value).toFixed(digits);

function toast(message) {
  byId('toast').textContent = message;
  byId('toast').classList.remove('hidden');
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>byId('toast').classList.add('hidden'),4200);
}

async function api(path, data=null, options={}) {
  if(localPreview) throw new Error('本地预览不能连接底盘，请通过小车网址登录');
  const {timeoutMs=1800,...fetchOptions}=options;
  const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),timeoutMs);
  try {
    const init={credentials:'same-origin',signal:controller.signal,...fetchOptions};
    if(data!==null) {
      init.method='POST'; init.headers={'Content-Type':'application/json'};
      init.body=JSON.stringify({csrf,...data});
    }
    const started=performance.now();
    const response=await fetch(path,init), value=await response.json();
    if(value && typeof value==='object')Object.defineProperty(value,'_transport',{value:{started,received:performance.now()},enumerable:false});
    if(!response.ok) {
      if(response.status===401 && path!=='/api/login') showLogin();
      const error=new Error(value.error || '请求失败');error.status=response.status;error.code=value.code;throw error;
    }
    return value;
  } finally {clearTimeout(timeout);}
}

function showLogin() {
  window.TulayH7?.onHidden();
  window.TulayNavigation?.deactivate();
  statusChannel?.close();statusChannel=null;
  clearTimeout(networkTimer);
  stopHeld(); authenticated=false; csrf='';
  byId('appView').classList.add('hidden'); byId('loginView').classList.remove('hidden');
}

function openApp(value) {
  csrf=value.csrf; metadata=value.metadata; authenticated=true;
  byId('loginView').classList.add('hidden');byId('appView').classList.remove('hidden');
  let saved;
  try {saved=JSON.parse(localStorage.getItem('norco-web-settings') || 'null');} catch(_) {}
  if(saved) {
    try {validate(saved); settings=saved;} catch(_) {}
  }
  writeInputs();
  byId('linearSpeed').max=metadata.limits.linear_mps;
  byId('angularSpeed').max=metadata.limits.angular_radps;
  byId('linearAccel').max=metadata.acceleration_limits.linear_accel_mps2;
  byId('angularAccel').max=metadata.acceleration_limits.angular_accel_radps2;
  byId('limitLabel').textContent='上限 '+metadata.limits.linear_mps+' m/s · '+metadata.limits.angular_radps+
    ' rad/s · '+metadata.limits.wheel_rpm+' RPM。加速度上限 '+number(metadata.acceleration_limits.linear_accel_mps2,3)+
    ' m/s²、'+number(metadata.acceleration_limits.angular_accel_radps2,3)+' rad/s²；实际反馈受轮速分辨率影响。';
  byId('motionDuration').max=metadata.max_timed_motion_s || 10;
  let savedTask;
  try {savedTask=JSON.parse(localStorage.getItem('norco-web-task-settings') || 'null');} catch(_) {}
  const minimum=Math.max(1,metadata.point_supervision_timeout_min_s ?? 1), maximum=metadata.point_supervision_timeout_max_s ?? 30;
  const proposed=Number(savedTask?.supervision_timeout_s ?? metadata.point_supervision_timeout_s ?? 5);
  taskSupervisionSeconds=Number.isFinite(proposed) && proposed>=minimum && proposed<=maximum ? proposed : (metadata.point_supervision_timeout_s ?? 5);
  byId('pointSupervisionSeconds').min=minimum;byId('pointSupervisionSeconds').max=maximum;
  byId('pointSupervisionSeconds').value=taskSupervisionSeconds;
  byId('pointSupervisionHint').textContent='可设 '+minimum+'～'+maximum+' 秒；超过所设时间没有新监督消息才取消。单点 / 多点通用，下次启动生效；设大后断联取消也会更晚。';
  updateGoalHeadingControls();
  resizeMap();
  networkFormLoaded=false;
  networkAccessDirty=false;
  if(window.TulayTelemetry) {
    statusChannel?.close();
    statusChannel=new window.TulayTelemetry({request:path=>api(path,null,{timeoutMs:1200}),snapshot:render,
      failure:statusRefreshFailed,since:()=>sequence,metrics:value=>window.TulayConsole?.connection(value)});
    statusChannel.configure(value);
  }
  window.TulayConsole?.start(metadata);
  refreshNetwork();
}

function renderNetwork(value) {
  if(!value.available || !Array.isArray(value.interfaces)) {
    byId('networkUpdated').textContent=value.reason || '网络信息尚未就绪';return;
  }
  const uplink=value.upstream || {}, hotspot=value.hotspot || {}, router=value.router || {}, access=value.access || {};
  byId('networkUrl').value=value.primary_url;
  byId('networkUplinkSsid').textContent=uplink.ssid || (uplink.name ? '有线上联网' : '未连接');
  byId('networkUplinkInfo').textContent=[uplink.name,(uplink.addresses || []).join(' / '),
    uplink.signal_pct!=null?'信号 '+uplink.signal_pct+'%':null].filter(Boolean).join(' · ') || '无默认上联网';
  byId('networkHotspotSsid').textContent=hotspot.ssid || '热点未就绪';
  byId('networkHotspotInfo').textContent=[hotspot.name,(hotspot.addresses || []).join(' / ')].filter(Boolean).join(' · ') || '--';
  byId('networkRouterName').textContent=router.router_name || '外置路由器';
  byId('networkRouterStatus').textContent=value.request_via_router?'当前已通过已记录的路由器访问小车':router.lease?
    '已检测到路由器上联小车热点：'+router.lease.ip:'热点中尚未检测到路由器；可使用同网段的已开放地址';
  byId('networkRouterWifi').textContent=[router.router_ssid_24g,router.router_ssid_5g].filter(Boolean).join(' / ') || '尚未记录 Wi-Fi 名称';
  byId('networkRouterTarget').textContent=router.upstream_target || 'NORCO-CAR';
  byId('networkRouterAdmin').href=router.admin_url;
  byId('networkConnectionTag').textContent=value.request_via_router?'通过路由器访问':access.current_address?'当前入口 '+access.current_address:'网络状态已更新';
  byId('networkAccessHint').textContent='NORCO-CAR 使用此固定地址；连接其他 Wi-Fi 或外接路由器时，使用下方对应的已开放网址。';
  const roles={hotspot:'小车热点',uplink:'上联网',wired:'有线局域网',sensor:'雷达专用'};
  const opened=byId('networkOpenedUrls');opened.replaceChildren();
  for(const address of access.listening_addresses || []) {
    const link=document.createElement('a');link.href='http://'+address+':'+access.port+'/';
    link.textContent=link.href;link.target='_blank';link.rel='noopener noreferrer';opened.append(link);
  }
  if(!access.listening_addresses?.length)opened.textContent='尚未读取已开放地址';
  byId('networkAddressFields').disabled=!access.configurable;
  const choices=byId('networkAddressChoices');choices.replaceChildren();
  for(const entry of value.interfaces) {
    if(entry.role==='sensor')continue;
    for(const ip of entry.addresses || []) {
      const option=document.createElement('option');option.value=ip;
      option.textContent=entry.name+(entry.ssid?' · '+entry.ssid:'');choices.append(option);
    }
  }
  const explicit=byId('networkExplicitAddresses');explicit.replaceChildren();
  for(const ip of access.enabled_addresses || []) {
    const row=document.createElement('div');row.className='network-explicit-row';
    const text=document.createElement('span');
    const following=value.interfaces.some(entry=>(access.enabled_interface_macs || []).includes(entry.mac) && entry.addresses?.includes(ip));
    text.textContent=ip+' · '+((access.listening_addresses || []).includes(ip)?'已开放':'等待小车接口拥有此地址')+(following?' · 同时按网卡开放':'');
    const remove=document.createElement('button');remove.type='button';remove.textContent='移除单地址设置';
    remove.disabled=!access.configurable || (ip===access.current_address && !following);
    remove.addEventListener('click',()=>saveNetworkAddress('remove',ip));
    row.append(text,remove);explicit.append(row);
  }
  if(!networkAccessDirty) {
    const options=byId('networkAccessOptions');options.replaceChildren();
    for(const entry of value.interfaces) {
      if(entry.role==='sensor' || !entry.mac || !entry.addresses?.length)continue;
      const fixed=entry.addresses.every(ip=>(access.required_addresses || []).includes(ip));
      const label=document.createElement('label');label.className='network-access-option';
      const input=document.createElement('input');input.type='checkbox';input.dataset.networkMac=entry.mac;
      input.checked=fixed || (access.enabled_interface_macs || []).includes(entry.mac);
      input.disabled=fixed || !access.configurable;
      input.addEventListener('change',()=>{networkAccessDirty=true;});
      const text=document.createElement('span');
      const name=document.createElement('b');name.textContent=(roles[entry.role] || '接口')+' · '+entry.name+(entry.ssid?' · '+entry.ssid:'');
      const detail=document.createElement('small');detail.textContent=entry.addresses.join(' / ')+(fixed?' · 保留入口':'');
      text.append(name,detail);label.append(input,text);options.append(label);
    }
    byId('networkAccessFields').disabled=!access.configurable;
    if(!access.configurable)byId('networkAccessSaveHint').textContent='此预览实例未启用接口切换；正式服务启用后可应用。';
  }
  const list=byId('networkInterfaces');list.replaceChildren();
  for(const entry of value.interfaces) {
    const row=document.createElement('div');row.className='network-interface';
    const label=document.createElement('b');label.textContent=(roles[entry.role] || '接口')+' · '+entry.name;
    const address=document.createElement('span');address.textContent=(entry.addresses || []).join(' / ') || (entry.connected?'未分配 IPv4 地址':'未连接');
    row.append(label,address);list.append(row);
  }
  byId('networkUpdated').textContent='更新于 '+new Date(value.observed_at*1000).toLocaleTimeString()+' · 独立采集，不阻塞运动控制';
  if(!networkFormLoaded) {
    for(const [id,key] of [['routerName','router_name'],['routerAdminIp','router_admin_ip'],
      ['routerSsid24','router_ssid_24g'],['routerSsid5','router_ssid_5g'],['routerMode','router_mode']])
      byId(id).value=router[key] || '';
    byId('networkFields').disabled=false;networkFormLoaded=true;
  }
}

async function refreshNetwork(force=false) {
  if(localPreview || !authenticated || networkBusy)return;
  if(window.TulayConsole && window.TulayConsole.view!=='network' && !force) {
    clearTimeout(networkTimer);networkTimer=setTimeout(()=>refreshNetwork(),8000);return;
  }
  networkBusy=true;clearTimeout(networkTimer);
  try {renderNetwork(await api('/api/network'+(force?'?refresh=1':''),null,{timeoutMs:2500}));}
  catch(error) {byId('networkUpdated').textContent='网络信息刷新延迟：'+error.message;}
  finally {networkBusy=false;if(authenticated)networkTimer=setTimeout(()=>refreshNetwork(),8000);}
}

byId('refreshNetwork').addEventListener('click',()=>refreshNetwork(true));
async function saveNetworkAddress(action,address) {
  if(localPreview || !authenticated)return;
  const button=byId('networkAddressForm').querySelector('button[type="submit"]');button.disabled=true;
  try {
    await api('/api/network/access',{action,address},{timeoutMs:2500});
    byId('networkAccessSaveHint').textContent=action==='add'?'地址设置已保存，正在开放；请查看上方已开放网址。':'单地址设置已移除；按网卡开放的入口需在高级设置中关闭。';
    if(action==='add')byId('networkNewAddress').value='';
    refreshNetwork(true);setTimeout(()=>refreshNetwork(),2500);
  } catch(error) {byId('networkAccessSaveHint').textContent=error.message;}
  finally {button.disabled=false;}
}
byId('networkAddressForm').addEventListener('submit',event=>{
  event.preventDefault();saveNetworkAddress('add',byId('networkNewAddress').value.trim());
});
byId('networkAccessForm').addEventListener('submit',async event=>{
  event.preventDefault();if(localPreview || !authenticated)return;
  const selected=[...document.querySelectorAll('input[data-network-mac]:checked')]
    .filter(input=>!input.disabled).map(input=>input.dataset.networkMac);
  try {
    await api('/api/network/access',{interface_macs:selected},{timeoutMs:2500});
    networkAccessDirty=false;
    byId('networkAccessSaveHint').textContent='访问设置已保存，正在更新已开放网址；固定入口继续保留。';
    refreshNetwork(true);setTimeout(()=>refreshNetwork(),2500);
  } catch(error) {byId('networkAccessSaveHint').textContent=error.message;}
});
byId('copyNetworkUrl').addEventListener('click',async()=>{
  const input=byId('networkUrl');
  try {
    if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(input.value);
    else {input.focus();input.select();if(!document.execCommand('copy'))throw new Error('copy');}
    toast('控制地址已复制');
  } catch(_) {input.focus();input.select();toast('地址已选中，请复制');}
});
byId('networkForm').addEventListener('submit',async event=>{
  event.preventDefault();
  if(localPreview || !authenticated)return;
  const record={router_name:byId('routerName').value.trim(),router_admin_ip:byId('routerAdminIp').value.trim(),
    router_ssid_24g:byId('routerSsid24').value.trim(),router_ssid_5g:byId('routerSsid5').value.trim(),
    router_mode:byId('routerMode').value};
  try {
    await api('/api/network/settings',record,{timeoutMs:2500});
    byId('networkSaveHint').textContent='记录已保存。接入方式需在对应路由器管理页应用；管理员和 Wi-Fi 密码不保存在这里。';
    refreshNetwork(true);
  } catch(error) {byId('networkSaveHint').textContent=error.message;}
});

function validate(value) {
  const bounds={linear_mps:metadata.limits.linear_mps,angular_radps:metadata.limits.angular_radps,
    linear_accel_mps2:metadata.acceleration_limits.linear_accel_mps2,
    angular_accel_radps2:metadata.acceleration_limits.angular_accel_radps2};
  for(const key of Object.keys(bounds)) {
    if(!Number.isFinite(value[key]) || value[key]<=0 || value[key]>bounds[key])
      throw new Error('参数需为正数且不超过所示上限');
  }
}

function writeInputs() {
  byId('linearSpeed').value=settings.linear_mps;byId('angularSpeed').value=settings.angular_radps;
  byId('linearAccel').value=settings.linear_accel_mps2;byId('angularAccel').value=settings.angular_accel_radps2;
  let name='自定义';
  for(const button of document.querySelectorAll('[data-preset]')) {
    const p=metadata.presets[button.dataset.preset];
    const selected=settings.linear_mps===p.linear_mps && settings.angular_radps===p.angular_radps;
    button.classList.toggle('selected',selected); if(selected)name=p.name;
  }
  byId('presetName').textContent=name;
}

function saveSettings() {
  localStorage.setItem('norco-web-settings',JSON.stringify(settings));
}

let manualPointPicking=false;
function readTaskSupervision() {
  const text=byId('pointSupervisionSeconds').value.trim(), value=Number(text);
  const minimum=Math.max(1,metadata?.point_supervision_timeout_min_s ?? 1), maximum=metadata?.point_supervision_timeout_max_s ?? 30;
  if(!text || !Number.isFinite(value) || value<minimum || value>maximum)
    throw new Error('任务监督超时请输入 '+minimum+'～'+maximum+' 秒');
  return value;
}
byId('pointSupervisionSeconds').addEventListener('change',()=>{
  try {
    taskSupervisionSeconds=readTaskSupervision();
    try {localStorage.setItem('norco-web-task-settings',JSON.stringify({supervision_timeout_s:taskSupervisionSeconds}));} catch(_) {}
    toast('任务监督超时已设为 '+taskSupervisionSeconds+' 秒，下次启动任务生效');
  } catch(error){toast(error.message);byId('pointSupervisionSeconds').value=taskSupervisionSeconds;}
});

byId('loginForm').addEventListener('submit',async(event)=>{
  event.preventDefault();byId('loginButton').disabled=true;byId('loginError').textContent='';
  try {
    const value=await api('/api/login',{username:byId('username').value.trim(),password:byId('password').value});
    byId('password').value='';openApp(value);
  } catch(error) {byId('loginError').textContent=error.message;}
  finally {byId('loginButton').disabled=false;}
});

byId('applySettings').addEventListener('click',()=>{
  try {
    const proposed={linear_mps:Number(byId('linearSpeed').value),angular_radps:Number(byId('angularSpeed').value),
      linear_accel_mps2:Number(byId('linearAccel').value),angular_accel_radps2:Number(byId('angularAccel').value)};
    validate(proposed);settings=proposed;saveSettings();writeInputs();toast('参数已应用；设置本身不会启动运动');
  } catch(error) {toast(error.message);writeInputs();}
});
for(const button of document.querySelectorAll('[data-preset]')) {
  button.addEventListener('click',()=>{
    const p=metadata.presets[button.dataset.preset];
    settings={...settings,linear_mps:p.linear_mps,angular_radps:p.angular_radps};
    saveSettings();writeInputs();toast('已切换'+p.name+'档');
  });
}

function readinessMessage() {
  if(document.hidden)return '页面未处于前台，控制已停止';
  if(!latestControl || performance.now()-latestControlAt>500)return '等待新鲜的底盘反馈';
  const {status}=latestControl;
  if(['ESTOP','FAULT','OFFLINE'].includes(status.state))return (stateNames[status.state] || status.state)+'：'+(status.reason || '请检查后明确复位');
  if(latestControl.other ?? (status.owner && !latestControl.mine))return '底盘由其他来源控制，请先停车';
  if(!status.allow_motion)return '底盘当前处于只读模式';
  if(status.feedback_age_s>0.3 || status.web_age_s>0.5)return '底盘反馈过期，请检查连接';
  if(status.state==='STOPPING')return '底盘正在减速，保持按住可接续控制';
  return '当前运动已结束，请重新操作';
}

function paintHeld() {
  const pointToggle=byId('manualPointToggle');if(pointToggle){pointToggle.disabled=!canControl;pointToggle.textContent=manualPointPicking?'结束点选直达':'开启点选直达';pointToggle.setAttribute('aria-pressed',String(manualPointPicking));}
  for(const button of driveButtons) {
    button.classList.toggle('pressed',Boolean(active && button.dataset.drive===active.action));
    button.disabled=!canControl || Boolean(active && (active.timed || active.target));
  }
  byId('motionDuration').disabled=localPreview || Boolean(active);
  byId('pointSupervisionSeconds').disabled=localPreview || Boolean(active?.target || window.TulayH7?.activeJob);
  updateGoalHeadingControls();
  updateRouteControls();
  if(active) {
    const remaining=active.endsAt ? Math.max(0,(active.endsAt-performance.now())/1000) : null;
    byId('controlLabel').textContent=active.phase==='reconnecting' ? '正在接续控制' : active.phase==='waiting' ? '等待停稳' : active.phase==='starting' ? '正在接入' : active.target ? '选点移动' : active.timed ? '定时运行' : '按住控制';
    byId('motionCountdown').textContent=active.phase==='waiting' ? '正在减速并确认停稳；松键 / 松开按钮或点击停车可取消。' : active.target ? (({turn:active.point?.travel_direction==='reverse'?'调整倒车方向':'转向对准目标',drive:active.point?.travel_direction==='reverse'?'倒车驶向目标':'前进驶向目标',final_turn:'到点调整朝向',arrived:'已到达'}[active.point?.phase] || '正在接入选点')+' · 剩余距离 '+number(active.point?.distance_m,3)+' m'+(active.target.yaw_rad===undefined?'':' · 到点角差 '+number(active.point?.heading_error_rad*180/Math.PI,1)+'°')+' · 主控板闭环运行') : active.timed ? '剩余 '+(remaining===null?active.duration:remaining).toFixed(1)+' s · 点击停车可提前结束' : '按住运动，松开停车；可直接切换方向。';
    if(active.point?.route) {
      const route=active.point.route;
      byId('motionCountdown').textContent='第 '+route.index+'/'+route.total+' 点 · 第 '+route.lap+(route.loops?'/'+route.loops:' / 持续')+' 圈 · '+byId('motionCountdown').textContent;
    }
    if(active.point?.cross_track_m!==undefined && active.point?.cross_track_m!==null)
      byId('motionCountdown').textContent+=' · 横向误差 '+number(active.point.cross_track_m*100,1)+' cm';
    if(active.point?.transitioning)byId('controlLabel').textContent='减速衔接';

  } else {
    byId('controlLabel').textContent=canControl ? '可操作' : '等待就绪';
    byId('motionCountdown').textContent='方向键 / WASD 始终按住控制；前进 + 左右键可差速转向。';
  }
}

function stopHeld(beacon=false) {
  const previous=active;active=null;heldKeys.clear();pointSelectionSerial++;
  if(previous)for(const timer of ['timer','endTimer','waitTimer','pointTimer'])clearTimeout(previous[timer]);
  paintHeld();
  if(previous && previous.lease && csrf) {
    const data={csrf,lease:previous.lease};
    if(beacon && navigator.sendBeacon)
      navigator.sendBeacon('/api/control/release',new Blob([JSON.stringify(data)],{type:'application/json'}));
    else pendingRelease=api('/api/control/release',{lease:previous.lease},{keepalive:true,timeoutMs:500}).catch(()=>{});
  }
}

function updateReadiness(status, mine, observedAt=performance.now()) {
  if(observedAt<latestControlAt)return;
  latestControl={status,mine};latestControlAt=observedAt;
  const fresh=status.feedback_age_s!==null && status.feedback_age_s<=0.3 && (status.web_age_s===undefined || status.web_age_s<=0.5);
  const ownPreviousOwner=heldManual(active) && status.owner && status.owner===active.manualOwner;
  const other=Boolean(status.owner && !mine && !ownPreviousOwner);
  latestControl.other=other;
  const ready=Boolean(fresh && status.allow_motion && !other && ['DISABLED','RUNNING','STOPPING'].includes(status.state));
  canControl=ready && performance.now()-observedAt<=500;
  if(active && (!ready || (active.phase==='running' && (status.state!=='RUNNING' || !mine)))) {
    // Display snapshots can lag a successful command. Let the authenticated
    // command response decide whether this held lease needs recovery or stop.
    if(ready && heldManual(active) && (['DISABLED','STOPPING'].includes(status.state) || ownPreviousOwner)) {
      paintHeld();return;
    }
    stopHeld();toast(readinessMessage());
  }
  paintHeld();
}

function queueAcquire(state) {
  acquireChain=acquireChain.then(async()=>{
    await pendingRelease;
    if(active!==state || document.hidden)return;
    if(performance.now()>state.waitUntil)throw new Error('等待停稳超时，已取消；请重新操作');
    state.phase=state.recovering?'reconnecting':(state.target || state.timed || !metadata?.manual_hold_recovery_supported)?'waiting':'starting';paintHeld();
    const request=state.route ? {route:state.route,loops:state.loops} : state.target ? {target:state.target} : state.timed ? {duration_s:state.duration} : {};
    if(state.target)request.supervision_timeout_s=state.supervision_timeout_s;
    if(!state.target && metadata?.manual_sequence_supported)request.manual_sequence=true;
    if(state.recovering){request.recovery_epoch=state.recovery_epoch;request.recover_lease=state.recoverLease;}
    const grant=await api('/api/control/acquire',request,{timeoutMs:state.target?1000:request.manual_sequence?1500:500});
    if(active!==state || document.hidden) {
      if(grant.lease)await api('/api/control/release',{lease:grant.lease},{timeoutMs:500}).catch(()=>{});
      return;
    }
    if(grant.waiting) {
      updateReadiness(grant.status,false);
      if(active===state)state.waitTimer=setTimeout(()=>queueAcquire(state),60);
      return;
    }
    Object.assign(state,grant);state.phase='starting';paintHeld();
    if(state.target)await startPoint(state);else if(state.manual_sequence)startManualStream(state);else await heartbeat(state);
  }).catch(error=>{if(active===state){stopHeld();toast(error.name==='AbortError'?'控制响应超时，已取消；请检查连接后重新操作':error.message);}});
}

function startHeld(action, source, options={}) {
  if(document.hidden)return;
  if(options.target && !mapControlAllowed()){toast('地图与当前定位尚未对齐，请等待定位或返回里程计视图');return;}
  if(active && !active.timed && !active.target && !options.timed && !options.target) {
    const changed=active.action!==action;
    active.action=action;active.source=source;paintHeld();
    if(changed && active.manual_sequence && !active.recovering && Number.isInteger(active.manualNext))manualPump(active,true);
    return;
  }
  if(!canControl || performance.now()-latestControlAt>500) {toast(readinessMessage());return;}
  if(options.target) {
    try {options={...options,supervision_timeout_s:options.supervision_timeout_s ?? readTaskSupervision()};}
    catch(error){toast(error.message);return;}
  }
  if(active)stopHeld();
  const state={action,source,lease:null,token:null,phase:'waiting',waitUntil:performance.now()+3500,...options};
  active=state;paintHeld();queueAcquire(state);
}

function consumePointOutcome(state,point) {
  if(!point || point.lease!==state.lease)return true;
  state.point=point;
  if(point.path_start && point.path_end)selectedPath=[point.path_start,point.path_end];
  if(point.target)selectedTarget={...point.target};
  if(['completed','cancelled'].includes(point.state)) {
    stopHeld();toast(point.reason || (point.state==='completed'?'已到达目标范围':'选点已取消'));return false;
  }
  return true;
}

function acceptPointReply(state,reply,observedAt) {
  if(active!==state)return;
  if(!consumePointOutcome(state,reply.point))return;
  state.lastPointAck=performance.now();state.phase='point';
  if(reply.status)render({status:reply.status,mine:true,trail:[],point:reply.point},observedAt);
  paintHeld();
}

async function startPoint(state) {
  const payload={...settings,lease:state.lease,goal_token:state.goal_token,sequence:0};
  let reply;
  for(let attempt=0;attempt<2;attempt++) {
    if(active!==state || document.hidden)return;
    try {reply=await api('/api/control/point_start',payload,{timeoutMs:Math.min(2000,Math.max(650,state.supervision_timeout_s*400))});break;}
    catch(error) {if(error.status || attempt===1)throw error;}
  }
  if(active!==state)return;
  state.pointSequence=0;state.pointInFlight=0;
  acceptPointReply(state,reply,performance.now());
  if(active!==state)return;
  const remaining=reply.point?.remaining_s || metadata.point_timeout_s || 180;
  if(!(state.route && state.loops===0))state.endTimer=setTimeout(()=>{if(active===state){stopHeld();toast('导航总运行超时，已请求停车');}},remaining*1000);
  pointPump(state);
}

function pointPump(state) {
  if(active!==state)return;
  if(document.hidden){stopHeld(true);return;}
  if(performance.now()-state.lastPointAck>state.supervision_timeout_s*1000+100){stopHeld();toast('选点监督连接超过'+state.supervision_timeout_s+'秒未确认，已取消目标；请检查连接后重新选点');return;}
  state.pointTimer=setTimeout(()=>pointPump(state),120);
  if(state.pointInFlight>=2)return;
  state.pointInFlight++;
  const sequence=++state.pointSequence;
  api('/api/control/point_heartbeat',{lease:state.lease,goal_token:state.goal_token,sequence},{timeoutMs:Math.min(2000,Math.max(650,state.supervision_timeout_s*400))})
    .then(reply=>{
      if(active!==state || sequence<(state.lastPointSequence || 0))return;
      state.lastPointSequence=sequence;acceptPointReply(state,reply,performance.now());
    }).catch(error=>{
      if(active===state && error.status && error.status<500){stopHeld();toast(error.message);}
      else if(active===state){byId('connectionLabel').textContent='选点监督回复延迟，正在确认连接';}
    }).finally(()=>{state.pointInFlight--;});
}

function startManualStream(state) {
  state.recovering=false;
  state.manualGeneration=(state.manualGeneration || 0)+1;
  state.manualNext=0;state.manualInFlight=0;state.manualAck=-1;state.lastManualAck=performance.now();
  if(state.timed){
    state.endsAt=performance.now()+state.duration*1000;
    state.endTimer=setTimeout(()=>{if(active===state){stopHeld();toast('定时点动已结束，已请求停车');}},state.duration*1000);
  }
  manualPump(state);
}

function recoverHeldManual(state) {
  if(active!==state || !heldManual(state) || document.hidden || !authenticated)return false;
  if(state.recovering)return true;
  state.recovering=true;state.manualGeneration=(state.manualGeneration || 0)+1;
  clearTimeout(state.timer);
  state.recoverLease=state.lease;
  // A new acquisition is explicit fresh held input; never reuse an expired token.
  state.lease=null;state.token=null;state.phase='reconnecting';state.waitUntil=performance.now()+3500;
  paintHeld();queueAcquire(state);return true;
}

function heldManual(state=active) {
  return Boolean(state && !state.timed && !state.target && state.manual_sequence &&
    Number.isSafeInteger(state.recovery_epoch));
}

function manualPump(state,urgent=false) {
  if(active!==state)return;
  if(document.hidden){stopHeld(true);return;}
  if(performance.now()-state.lastManualAck>1200){stopHeld();toast('控制回复持续延迟，已请求停车；请检查连接后重新操作');return;}
  clearTimeout(state.timer);state.timer=setTimeout(()=>manualPump(state),80);
  // Keep one bounded extra slot for direction changes while normal replies lag.
  if(state.manualInFlight>=(urgent?5:4))return;
  const sequence=state.manualNext++,startedAt=performance.now(),generation=state.manualGeneration;state.manualInFlight++;
  api('/api/control/command',{...settings,action:state.action,lease:state.lease,token:state.token,sequence},{timeoutMs:1200})
    .then(reply=>{
      if(active!==state || generation!==state.manualGeneration || !reply.accepted || sequence<=state.manualAck)return;
      state.manualAck=sequence;state.lastManualAck=performance.now();state.phase='running';
      if(reply.status?.owner)state.manualOwner=reply.status.owner;
      if(reply.status)updateReadiness(reply.status,true,startedAt);
      if(active===state)paintHeld();
    }).catch(error=>{
      if(active!==state || generation!==state.manualGeneration)return;
      if(error.code==='manual_lease_expired' && recoverHeldManual(state))return;
      if(error.status && error.status<500){stopHeld();toast(error.message);}
      else if(active===state)byId('connectionLabel').textContent='控制回复延迟，正在确认连接';
    }).finally(()=>{if(generation===state.manualGeneration)state.manualInFlight--;});
}

async function heartbeat(state) {
  if(active!==state)return;
  if(document.hidden) {stopHeld();return;}
  const startedAt=performance.now();
  if((state.timed || state.target) && !state.endsAt) {
    const duration=state.target ? (metadata.point_timeout_s || 90) : state.duration;
    state.endsAt=startedAt+duration*1000;
    state.endTimer=setTimeout(()=>{
      if(active===state){stopHeld();toast(state.target?'选点移动超时，已请求停车':'定时点动已结束，已请求停车');}
    },duration*1000);
  }
  try {
    const reply=await api('/api/control/command',{...settings,action:state.action,lease:state.lease,token:state.token},{timeoutMs:400});
    if(active!==state)return;
    if(reply.completed){stopHeld();toast('已到达选点容差范围，已请求停车');return;}
    state.token=reply.token;state.phase='running';
    updateReadiness(reply.status,true);
    if(active===state)state.timer=setTimeout(()=>heartbeat(state),Math.max(0,80-(performance.now()-startedAt)));
  } catch(error) {
    if(active===state){stopHeld();toast(error.name==='AbortError'?'控制响应超时，已请求停车；请重新操作':error.message);}
  }
}

async function globalOperation(op) {
  stopHeld();
  try {
    // Stop/estop must not wait behind a slow release HTTP request.
    const reply=await api('/api/control/'+op,{});
    if(reply.status)updateReadiness(reply.status,false);
    toast(op==='reset'?'复位请求已处理；不会恢复旧动作':op==='estop'?'软件急停已请求，需明确复位':'已请求停车，等待反馈停稳');
  } catch(error){toast(error.message);}
}
byId('stopButton').addEventListener('click',()=>globalOperation('stop'));
byId('padStop').addEventListener('click',()=>globalOperation('stop'));
byId('estopButton').addEventListener('click',()=>globalOperation('estop'));
byId('resetButton').addEventListener('click',()=>globalOperation('reset'));
byId('logoutButton').addEventListener('click',async()=>{
  stopHeld();try{await pendingRelease;await api('/api/logout',{});}catch(_){}showLogin();
});
for(const button of document.querySelectorAll('[data-control-mode]'))button.addEventListener('click',()=>{
  stopHeld();manualPointPicking=false;
  if(button.dataset.controlMode==='point' && !manualPointFrame())return;
  controlMode=button.dataset.controlMode;
  for(const item of document.querySelectorAll('[data-control-mode]'))item.classList.toggle('selected',item===button);
  byId('timedFields').classList.toggle('hidden',controlMode!=='timed');
  byId('manualPointFields').classList.toggle('hidden',controlMode!=='point');byId('manualDriveGrid').classList.toggle('hidden',controlMode==='point');
  byId('manualPointToggle').disabled=!canControl;
  byId('remoteHint').textContent=controlMode==='point'?'编码器到点直达；无需地图或定位':controlMode==='timed'?'设置时长，点击方向运行':'按住运动，松开停车';
});
byId('manualPointHeadingMode').addEventListener('change',()=>{byId('manualPointYaw').disabled=byId('manualPointHeadingMode').value!=='fixed';});
byId('manualPointToggle').addEventListener('click',()=>{
  if(controlMode!=='point')return;
  stopHeld();
  if(!manualPointPicking && !manualPointFrame())return;
  manualPointPicking=!manualPointPicking;
  if(manualPointPicking){window.TulayMapManager?.setPicking(false);if(window.TulayH7)window.TulayH7.pickingInitial=false;if(window.TulayNavigation)window.TulayNavigation.pickingAlignment=false;}
  byId('manualPointToggle').textContent=manualPointPicking?'结束点选直达':'开启点选直达';byId('manualPointToggle').setAttribute('aria-pressed',String(manualPointPicking));
  toast(manualPointPicking?'已开启手动到点：点击里程计网格即运动，无需地图定位':'已结束手动到点');
});
byId('manualPointStop').addEventListener('click',()=>{manualPointPicking=false;byId('manualPointToggle').textContent='开启点选直达';globalOperation('stop');});
function manualPointFrame(){
  if(!mapFrameActive())return true;
  if(window.TulayNavigation?.showEncoderView?.()===false)return false;
  if(mapFrameActive()){toast('正在切换到独立里程计视图，请稍后重试');return false;}
  return true;
}
function manualPointTarget(clicked){
  try{
    if(!odomFresh || !rawOdom || performance.now()-rawOdomObservedAt>500)throw new Error('请等待新鲜编码器数据');
    const text=byId('manualPointSupervisionSeconds').value.trim(),seconds=Number(text);
    if(!text || !Number.isFinite(seconds) || seconds<1 || seconds>30)throw new Error('手动到点监督时间需为 1 至 30 秒');
    const fixed=byId('manualPointHeadingMode').value==='fixed',degrees=Number(byId('manualPointYaw').value);
    if(fixed && (!byId('manualPointYaw').value.trim() || !Number.isFinite(degrees) || Math.abs(degrees)>180))throw new Error('请输入有效的到点角度');
    const yaw=fixed?degrees*Math.PI/180:0;let target;
    if(mapFrameActive()){
      manualPointFrame();toast('已切到里程计网格，请重新点击目标位置');return;
    }
    const o=displayOrigin || {x:0,y:0,yaw:0},c=Math.cos(o.yaw),s=Math.sin(o.yaw);
    target={x_m:o.x+c*clicked.x-s*clicked.y,y_m:o.y+s*clicked.x+c*clicked.y};if(fixed)target.yaw_rad=Math.atan2(Math.sin(o.yaw+yaw),Math.cos(o.yaw+yaw));
    const maximum=metadata?.max_point_distance_m ?? 5,distance=Math.hypot(target.x_m-rawOdom.x_m,target.y_m-rawOdom.y_m);
    if(distance>maximum)throw new Error('手动直达单次最多 '+maximum+' m，当前距离 '+distance.toFixed(2)+' m');
    startHeld('point','manual-point',{target,supervision_timeout_s:seconds});
  }catch(error){toast(error.message);}
}
for(const button of driveButtons) {
  button.addEventListener('pointerdown',(event)=>{
    if(controlMode!=='hold')return;
    event.preventDefault();if(event.button!==0)return;
    button.setPointerCapture(event.pointerId);
    startHeld(button.dataset.drive,'pointer:'+event.pointerId);
  });
  button.addEventListener('click',()=>{
    if(controlMode!=='timed')return;
    const duration=Number(byId('motionDuration').value);
    if(!Number.isFinite(duration) || duration<0.2 || duration>(metadata.max_timed_motion_s || 10)) {toast('运行时长需在0.2至10秒之间');return;}
    startHeld(button.dataset.drive,'timed',{timed:true,duration});
  });
  for(const kind of ['pointerup','pointercancel','lostpointercapture'])
    button.addEventListener(kind,()=>{if(active && active.source.startsWith('pointer:'))stopHeld();});
  button.addEventListener('contextmenu',(event)=>event.preventDefault());
}
window.addEventListener('pointerup',()=>{if(active && active.source.startsWith('pointer:'))stopHeld();});
window.addEventListener('blur',()=>stopHeld(true));
window.addEventListener('pagehide',()=>stopHeld(true));
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopHeld(true);});
function keyboardAction() {
  const actions=[...heldKeys.values()];
  const forward=actions.includes('forward'), backward=actions.includes('backward');
  const left=actions.includes('spin_left'), right=actions.includes('spin_right');
  if((forward && backward) || (left && right))return null;
  if(forward && left)return 'arc_left';
  if(forward && right)return 'arc_right';
  return actions.at(-1) || null;
}
window.addEventListener('keydown',(event)=>{
  if(!authenticated || ['INPUT','TEXTAREA','SELECT'].includes(event.target.tagName) || event.target.isContentEditable)return;
  const key=event.key.toLowerCase();
  if(event.code==='Space'){event.preventDefault();if(!event.repeat)globalOperation('stop');return;}
  if(window.TulayConsole && window.TulayConsole.view!=='drive')return;
  if(!keyActions[key] || byId('viewerRemote')?.hidden)return;
  event.preventDefault();if(event.repeat || heldKeys.has(key))return;
  if(active && active.source!=='keyboard')stopHeld();
  heldKeys.set(key,keyActions[key]);
  const action=keyboardAction();
  if(action)startHeld(action,'keyboard');else stopHeld();
});
window.addEventListener('keyup',(event)=>{
  const key=event.key.toLowerCase();
  if(!heldKeys.delete(key))return;
  if(active && active.source==='keyboard') {
    const action=keyboardAction();
    if(action)startHeld(action,'keyboard');else stopHeld();
  }
});

// Display-only SE(2) transform. Raw feedback, trail samples and ROS frames stay unchanged.
function displayPosition(x, y, yaw=0) {
  if(!displayOrigin)return {x,y,yaw};
  const dx=x-displayOrigin.x, dy=y-displayOrigin.y;
  const c=Math.cos(displayOrigin.yaw), s=Math.sin(displayOrigin.yaw);
  const angle=yaw-displayOrigin.yaw;
  return {x:c*dx+s*dy,y:-s*dx+c*dy,yaw:Math.atan2(Math.sin(angle),Math.cos(angle))};
}

function clearLocalizedTrail() {
  localizedTrail = [];
  localizedTrailKey = null;
  previousLocalizedPose = null;
}

function recordLocalizedPose(key, pose, sampledAt) {
  if(!key || !pose || ![pose.x_m,pose.y_m,sampledAt].every(Number.isFinite))return;
  if(key!==localizedTrailKey) {
    clearLocalizedTrail();
    localizedTrailKey=key;
  }
  const previous=previousLocalizedPose;
  if(previous && sampledAt<=previous.at)return;
  const gap=previous ? sampledAt-previous.at : Infinity;
  const maxSpeed=metadata?.limits?.linear_mps ?? 0.30;
  // Keep short gaps connected, without drawing across a long outage or relocation.
  const start=!previous || gap>MAP_TRAIL_MAX_GAP_MS ||
    Math.hypot(pose.x_m-previous.x,pose.y_m-previous.y)>maxSpeed*gap/1000+0.12;
  const point={x:pose.x_m,y:pose.y_m,at:sampledAt,start};
  previousLocalizedPose=point;
  const last=localizedTrail.at(-1);
  if(!start && last && Math.hypot(point.x-last.x,point.y-last.y)<0.012)return;
  localizedTrail.push(point);
  if(localizedTrail.length>3000)localizedTrail.shift();
}

function displayedTrail() {
  if(mapFrameActive())return localizedTrailKey===window.TulayNavigation?.trailMapKey?.()?localizedTrail:[];
  return points.map(p=>displayPosition(p[1],p[2]));
}

function driveDisplayPose(view) {
  if(mapFrameActive()) {
    const aligned=rawOdom && view.mapAlignment && view.toDisplay(rawOdom.x_m,rawOdom.y_m,rawOdom.yaw_rad);
    if(aligned)return aligned;
    const nav=window.TulayNavigation;
    const p=nav?.confirmedLocalizationFresh?.()?nav.value.pose:null;
    return p?{x:p.x_m,y:p.y_m,yaw:p.yaw_rad}:null;
  }
  return pose || (localPreview?{x:0,y:0,yaw:0}:null);
}

// Display interpolation only. Neither the recorded trail nor command coordinates use it.
function animateDrivePose(target, now=performance.now()) {
  if(!target){animatedDrivePose=null;return null;}
  const key=mapFrameActive()?window.TulayNavigation?.displayKey?.():'odom';
  const previous=animatedDrivePose;
  if(!previous || previous.key!==key || now-previous.at>500 ||
      Math.hypot(target.x-previous.x,target.y-previous.y)>0.45) {
    return animatedDrivePose={...target,key,at:now,moving:false};
  }
  const yaw=target.yaw-previous.yaw;
  const angle=Math.atan2(Math.sin(yaw),Math.cos(yaw));
  const moving=Math.hypot(target.x-previous.x,target.y-previous.y)>0.001 || Math.abs(angle)>0.003;
  const blend=moving?1-Math.exp(-Math.max(0,now-previous.at)/85):1;
  return animatedDrivePose={
    x:previous.x+(target.x-previous.x)*blend,
    y:previous.y+(target.y-previous.y)*blend,
    yaw:previous.yaw+angle*blend,key,at:now,moving
  };
}

function paintOdometry() {
  pose=rawOdom ? displayPosition(rawOdom.x_m,rawOdom.y_m,rawOdom.yaw_rad) : null;
  const values={xValue:[pose?.x,'m',3],yValue:[pose?.y,'m',3],
    yawValue:[pose ? pose.yaw*180/Math.PI : undefined,'°',1],
    distanceValue:[rawOdom ? Math.max(0,rawOdom.distance_total_m-distanceOffset) : undefined,'m',3]};
  for(const [id,[value,unit,digits]] of Object.entries(values))byId(id).textContent=number(value,digits)+' '+unit;
  byId('distanceLabel').textContent=distanceCleared ? '清空后累计距离' : '底盘累计距离';
  byId('odomTag').textContent=mapFrameActive()?'MAP':displayOrigin ? '本页原点' : 'ODOM';
  const mode=window.TulayConsole?.modeText?.() || (displayOrigin ? '本页原点视图' : '里程计视图');
  const modeLabel=byId('modeLabel');
  if(modeLabel.textContent!==mode)modeLabel.textContent=mode;
  const shownAlignment=mapFrameActive()?window.TulayDriveMap?.view().mapAlignment:null;
  byId('frameLabel').textContent=mapFrameActive()?(shownAlignment?(shownAlignment.stale?'map 坐标 · 定位更新中，保留显示对齐':'map 坐标 · 已对齐里程计'):'map 坐标 · 等待定位对齐'):displayOrigin ? '本页原点 · ROS odom 保持不变' : '编码器里程计 · 底盘坐标';
  byId('setOrigin').disabled=!odomFresh || !rawOdom || mapFrameActive();
  const legend=byId('driveTrailLegend');
  if(legend)legend.textContent=mapFrameActive()?'定位轨迹':'编码器轨迹';
  byId('clearTrail').disabled=(!rawOdom && !points.length) || !mapControlAllowed();
  byId('restoreOdom').disabled=(!displayOrigin && !distanceCleared) || mapFrameActive();
  updateGoalHeadingControls();
  updateRouteControls();
  if(mapControlAllowed()){
    if(camera.fitted)fitTrail(camera.scale);
  }
}

function clearDisplay(setOrigin=false) {
  if(!mapControlAllowed() || (setOrigin && mapFrameActive())){toast('请先返回里程计视图');return;}
  if(!rawOdom || (setOrigin && !odomFresh)) {toast('请等待新鲜的实车里程计数据');return;}
  if(setOrigin)displayOrigin={x:rawOdom.x_m,y:rawOdom.y_m,yaw:rawOdom.yaw_rad};
  distanceOffset=rawOdom.distance_total_m;distanceCleared=true;
  points=[];trailFloor=sequence;clearLocalizedTrail();animatedDrivePose=null;
  camera.follow=true;camera.fitted=false;
  paintOdometry();drawMap();
  toast(setOrigin ? '当前位置和朝向已设为本页原点；轨迹、显示距离已清零，ROS 里程计保持不变' : '已清空本页轨迹和显示距离，坐标保持不变');
}

function render(value, observedAt=performance.now()) {
  if(observedAt<latestControlAt)return;
  pollFailures=0;firstPollErrorAt=null;lastStatusReplyAt=performance.now();
  if(active?.target && value.point)consumePointOutcome(active,value.point);
  const status=value.status, odom=status.odometry || {}, feedback=status.feedback || {};
  const processChanged=baseProcess!==status.process_id && status.process_id!==undefined;
  if(processChanged) {
    if(baseProcess!==null){selectedPath=null;selectedTarget=null;toast('底盘里程计已重置，显示轨迹已清除');}
    points=[];sequence=0;trailFloor=0;displayOrigin=null;distanceOffset=0;distanceCleared=false;rawOdom=null;
    baseProcess=status.process_id;odomHistory=[];clearLocalizedTrail();animatedDrivePose=null;window.TulayNavigation?.resetFrame();
    if(!mapFrameActive() && mapControlAllowed()){camera.follow=true;camera.fitted=false;}
  }
  const fresh=status.feedback_age_s!==null && status.feedback_age_s<=0.3 && status.web_age_s<=0.5 && performance.now()-observedAt<=500;
  const locked=['FAULT','ESTOP','OFFLINE'].includes(status.state);
  updateReadiness(status,value.mine,observedAt);
  byId('connectionDot').className='dot'+(fresh?'':' warn');
  byId('connectionLabel').textContent=fresh?'实时连接':status.state==='OFFLINE'?'网页已连接 · 底盘离线':'网页已连接 · 反馈延迟';
  if(window.TulayConsole?.updateMotionBadge)window.TulayConsole.updateMotionBadge(status,fresh);
  else {
    byId('statePill').textContent=stateNames[status.state] || status.state;
    byId('statePill').classList.toggle('bad',locked || !fresh);
  }
  byId('reasonLabel').textContent=status.reason || '--';
  byId('healthDot').className='dot'+(locked || !fresh?' bad':'');
  byId('faultLabel').textContent='故障码 '+(feedback.fault_left_hex || '--')+' / '+(feedback.fault_right_hex || '--');
  window.TulayConsole?.update(status,value.mine);
  byId('feedbackLabel').textContent='反馈 '+number(status.feedback_age_s,3)+' s';
  byId('ownerLabel').textContent=status.owner ? (value.mine?'本网页控制':'其他来源 '+status.owner) : '无控制来源';
  paintHeld();
  byId('actualLinear').textContent=number(odom.linear_mps,3);
  byId('actualAngular').textContent=number(odom.angular_radps,3);
  const targets=status.physical_target_rpm || [], speeds=status.physical_feedback_rpm || [];
  byId('leftRpm').textContent=number(targets[0],1)+' / '+number(speeds[0],1)+' RPM';
  byId('rightRpm').textContent=number(targets[1],1)+' / '+number(speeds[1],1)+' RPM';
  byId('leftCurrent').textContent=number(feedback.current_left_A,1);
  byId('rightCurrent').textContent=number(feedback.current_right_A,1);
  byId('voltage').textContent=number(feedback.bus_voltage_V,2);
  window.TulayConsole?.updateBattery(feedback.bus_voltage_V,fresh && status.state!=='OFFLINE');
  byId('temperature').textContent=number(feedback.driver_temperature_C,1);
  byId('updateLabel').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN');
  if(value.trail_reset) {
    // A restarted web stream can restart its sequence while the chassis keeps its pose.
    if((value.trail.at(-1)?.[0] ?? 0)<sequence)trailFloor=0;
    points=[];sequence=0;
  }
  for(const point of value.trail) {
    if(point[0]>sequence) {
      if(point[0]>trailFloor)points.push(point);
      sequence=point[0];
    }
  }
  if(points.length>3000)points=points.slice(-3000);
  const validOdom=['x_m','y_m','yaw_rad','distance_total_m'].every(key=>Number.isFinite(odom[key]));
  odomFresh=Boolean(fresh && validOdom);
  if(validOdom) {
    rawOdom={...odom};
    if(odomFresh && (status.feedback_age_s || 0)+(status.web_age_s || 0)<=.5){
      rawOdomObservedAt=observedAt;
      const at=observedAt-1000*((status.feedback_age_s || 0)+(status.web_age_s || 0));
      if(!odomHistory.length || at>odomHistory.at(-1).at)odomHistory.push({at,...odom});
      if(odomHistory.length>64)odomHistory=odomHistory.slice(-64);
    }
    byId('mapEmpty').classList.add('hidden');
  }
  paintOdometry();drawMap();
}

async function poll() {
  if(authenticated && statusChannel) {statusChannel.tick();setTimeout(poll,100);return;}
  if(authenticated) {
    try {const requestedAt=performance.now();render(await api('/api/status?since='+sequence,null,{timeoutMs:1200}),requestedAt);}
    catch(error) {
      statusRefreshFailed();
    }
  }
  setTimeout(poll,100);
}

function statusRefreshFailed() {
  const now=performance.now();pollFailures++;
  if(firstPollErrorAt===null)firstPollErrorAt=now;
  const recent=now-latestControlAt<=500;
  const commandFresh=heldManual() && active.phase==='running' && now-active.lastManualAck<=500;
  if(!recent){odomFresh=false;if(!commandFresh)canControl=false;byId('setOrigin').disabled=true;}
  if(active && !active.target && !commandFresh){canControl=false;stopHeld();}
  paintHeld();
  const silence=Number.isFinite(lastStatusReplyAt)?now-lastStatusReplyAt:now-firstPollErrorAt;
  if(silence>=1500){
    window.TulayConsole?.updateBattery(null,false);
    if(latestControl?.status)window.TulayConsole?.updateMotionBadge?.(latestControl.status,false);
  }
  if(pollFailures===1 && silence<1500)return;
  const disconnected=pollFailures>=3 && silence>=3000;
  byId('connectionDot').className='dot'+(disconnected?' bad':' warn');
  byId('connectionLabel').textContent=disconnected?'网络连接中断，正在重连':active?.target?'显示刷新延迟，选点由主控板监督':'连接延迟，正在重试';
}

const canvas=byId('map'), context=canvas.getContext('2d');

// Map drawing uses a rotated viewport. Convert pointer offsets back into that
// viewport before applying the usual screen-to-map projection.
function mapViewport(width, height) {
  return mapQuarterTurns % 2 ? {width:height, height:width} : {width, height};
}

function mapPointerOffset(x, y) {
  switch (mapQuarterTurns) {
    case 1: return [y, -x];
    case 2: return [-x, -y];
    case 3: return [-y, x];
    default: return [x, y];
  }
}

function mapFrameActive(){return Boolean(window.TulayNavigation?.frameMode==='map' || window.TulayNavigation?.savedMap);}
function mapControlAllowed(){return !mapFrameActive() || window.TulayNavigation?.canOverlay?.()===true;}
window.TulayDriveMap={
  motionActive(){return Boolean(active);},
  cancelManualPointSelection(){
    manualPointPicking=false;
    if(active?.source==='manual-point')stopHeld();
    const button=byId('manualPointToggle');
    button.textContent='开启点选直达';
    button.setAttribute('aria-pressed','false');
    drawMap();
  },
  poseAt(at){
    if(!odomFresh || performance.now()-rawOdomObservedAt>500 || !odomHistory.length || !Number.isFinite(at))return null;
    const first=odomHistory[0],last=odomHistory.at(-1);
    if(at<first.at || at>last.at+300)return null;
    if(at>=last.at)return {...last};
    for(let i=1;i<odomHistory.length;i++){
      const a=odomHistory[i-1],b=odomHistory[i];if(at>b.at)continue;
      if(b.at-a.at>400)return null;
      const t=(at-a.at)/(b.at-a.at),dyaw=Math.atan2(Math.sin(b.yaw_rad-a.yaw_rad),Math.cos(b.yaw_rad-a.yaw_rad));
      return {x_m:a.x_m+(b.x_m-a.x_m)*t,y_m:a.y_m+(b.y_m-a.y_m)*t,yaw_rad:a.yaw_rad+dyaw*t};
    }return null;
  },
  view(){
    const mapFrame=mapFrameActive(),view={process:baseProcess,offline:mapFrame,fresh:odomFresh && performance.now()-rawOdomObservedAt<=500,
      scale:camera.scale,originYaw:mapFrame?0:(displayOrigin?.yaw || 0),poseAt:at=>this.poseAt(at)};
    if(mapFrame){view.controlAlignment=window.TulayNavigation?.alignment?.(view) || null;view.mapAlignment=window.TulayNavigation?.displayAlignment?.(view) || view.controlAlignment;}
    view.currentPose=()=>view.fresh && rawOdom?view.toDisplay(rawOdom.x_m,rawOdom.y_m,rawOdom.yaw_rad):null;
    view.toDisplay=(x,y,yaw=0)=>mapFrame?window.TulayNavigation?.wheelToMap?.(x,y,yaw,view):displayPosition(x,y,yaw);
    return view;
  },
  changeFrame(offline){
    if(active){toast('请先停车，再打开或切换保存地图');return false;}
    previousLocalizedPose=null;animatedDrivePose=null;
    manualPointPicking=false;byId('manualPointToggle').textContent='开启点选直达';byId('manualPointToggle').setAttribute('aria-pressed','false');
    pointSelectionSerial++;mapSelect=false;dragging=null;if(window.TulayMapManager)window.TulayMapManager.picking=false;
    byId('mapGoalToggle').textContent='地图加点';byId('mapGoalToggle').setAttribute('aria-pressed','false');
    byId('editRoute').setAttribute('aria-pressed','false');canvas.classList.remove('select-goal');
    if(offline && !mapFrameActive())liveCamera={...camera};
    if(!offline && mapFrameActive())camera=liveCamera || {...camera,follow:true,fitted:false};
    if(offline){camera.follow=false;camera.fitted=false;}
    return true;
  },
  fitRawPoints(values){this.fitDisplayPoints(values.map(p=>this.view().toDisplay(p[0],p[1])).filter(Boolean).map(p=>[p.x,p.y]));},
  fitDisplayPoints(values){
    if(!values.length)return;
    const xs=values.map(p=>p[0]),ys=values.map(p=>p[1]);
    const bounds=canvas.getBoundingClientRect(),b=mapViewport(bounds.width,bounds.height);
    if(b.width<100 || b.height<100)return;
    const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
    camera={x:(minX+maxX)/2,y:(minY+maxY)/2,scale:Math.max(2,Math.min(800,(b.width-60)/Math.max(.5,maxX-minX),(b.height-60)/Math.max(.5,maxY-minY))),follow:false,fitted:false};drawMap();
  },
  recordLocalizedPose,
  navigationChanged(){
    if(mapFrameActive() && active?.target && !mapControlAllowed()){stopHeld();toast('地图定位已失效，选点已请求停车');}
    paintOdometry();
  },
  refresh(){paintOdometry();drawMap();},resize:()=>resizeMap(),draw:()=>drawMap()
};
function resizeMap() {
  const bounds=canvas.getBoundingClientRect(), ratio=window.devicePixelRatio || 1;
  if(bounds.width<=0 || bounds.height<=0)return;
  const width=Math.max(1,Math.round(bounds.width*ratio)),height=Math.max(1,Math.round(bounds.height*ratio));
  if(canvas.width!==width)canvas.width=width;if(canvas.height!==height)canvas.height=height;
  if(camera.fitted)fitTrail(camera.scale);
  drawMap();
}
let mapDrawPending=false,mapDrawLast=-Infinity;
function drawMap() {
  if(typeof requestAnimationFrame!=='function'){paintMap();return;}
  if(mapDrawPending)return;
  mapDrawPending=true;
  const paint=()=>requestAnimationFrame(()=>{mapDrawPending=false;mapDrawLast=performance.now();paintMap();});
  const delay=Math.max(0,50-(performance.now()-mapDrawLast));
  if(delay>0)setTimeout(paint,delay);else paint();
}
function paintMap() {
  const bounds=canvas.getBoundingClientRect();if(bounds.width<=0 || bounds.height<=0)return;
  const palette=window.TulayConsole?.mapPalette() || {grid:"#dae4e8",axis:"#a3b7bf",label:"#8a9ea5",path:"#8d9b64",route:"#c98c42",routeFill:"#fff9ed",routeText:"#8c591e",trail:"#2caa91",start:"#fff",target:"#d38b28",targetFill:"#d38b2820",heading:"#bd7418",aura:"#087f7a13",wheel:"#2d4f59",car:"#087f7a",carStroke:"#fff",carArrow:"#c3ede4"};
  const ratio=window.devicePixelRatio || 1;
  const width=canvas.width/ratio,height=canvas.height/ratio;
  const {width:w,height:h}=mapViewport(width,height);
  context.setTransform(ratio,0,0,ratio,0,0);
  context.clearRect(0,0,width,height);
  const step=gridStep();
  let animating=false;
  context.save();
  try {
    if(mapQuarterTurns) {
      context.translate(width/2,height/2);
      context.rotate(mapQuarterTurns*Math.PI/2);
      context.translate(-w/2,-h/2);
    }
    const view=window.TulayDriveMap.view(),offline=mapFrameActive() && !view.mapAlignment,showRobot=window.TulayNavigation?.byId?.('navShowRobot')?.checked!==false;
    const displayPose=animateDrivePose(driveDisplayPose(view));
    animating=Boolean(displayPose?.moving && (showRobot || camera.follow));
    if(displayPose && camera.follow){camera.x=displayPose.x;camera.y=displayPose.y;}
    const project=(x,y)=>[w/2+(x-camera.x)*camera.scale,h/2-(y-camera.y)*camera.scale];
    const shown=(x,y,yaw=0)=>view.toDisplay(x,y,yaw);
    window.TulayNavigation?.renderBackground(context,view,project,w,h);
    context.lineWidth=1;context.strokeStyle=palette.grid;
    const left=camera.x-w/2/camera.scale, right=camera.x+w/2/camera.scale;
    const bottom=camera.y-h/2/camera.scale, top=camera.y+h/2/camera.scale;
    context.beginPath();
    for(let x=Math.floor(left/step)*step;x<=right;x+=step){const [sx]=project(x,0);context.moveTo(sx,0);context.lineTo(sx,h);}
    for(let y=Math.floor(bottom/step)*step;y<=top;y+=step){const [,sy]=project(0,y);context.moveTo(0,sy);context.lineTo(w,sy);}
    context.stroke();
    const [ox,oy]=project(0,0);context.strokeStyle=palette.axis;context.setLineDash([5,5]);context.beginPath();
    context.moveTo(0,oy);context.lineTo(w,oy);context.moveTo(ox,0);context.lineTo(ox,h);context.stroke();context.setLineDash([]);
    context.fillStyle=palette.label;context.font='10px sans-serif';
    if(ox>=0 && ox<w && oy>=0 && oy<h){context.fillText('0, 0',ox+7,oy+14);}
    context.fillText('+X',w-33,Math.min(h-30,Math.max(75,oy-7)));
    context.fillText('+Y',Math.min(w-50,Math.max(20,ox+7)),75);
    if(!offline && selectedPath) {
      context.save();context.setLineDash([7,5]);context.strokeStyle=palette.path;context.lineWidth=1.5;context.beginPath();
      selectedPath.forEach((p,i)=>{const q=shown(p[0],p[1]);const [x,y]=project(q.x,q.y);i?context.lineTo(x,y):context.moveTo(x,y);});context.stroke();context.restore();
    }
    const trail=displayedTrail();
    if(showRobot && trail.length) {
      context.lineWidth=2.3;context.strokeStyle=palette.trail;context.lineJoin='round';context.lineCap='round';context.beginPath();
      trail.forEach((p,i)=>{
        const [x,y]=project(p.x,p.y);
        if(!i || p.start)context.moveTo(x,y);else context.lineTo(x,y);
      });
      context.stroke();
      const [x,y]=project(trail[0].x,trail[0].y);
      context.fillStyle=palette.start;context.beginPath();context.arc(x,y,4,0,Math.PI*2);context.fill();context.stroke();
    }
    if(!offline && selectedTarget) {
      const target=shown(selectedTarget.x_m,selectedTarget.y_m);
      const [tx,ty]=project(target.x,target.y);
      context.strokeStyle=palette.target;context.fillStyle=palette.targetFill;context.lineWidth=2;
      context.beginPath();context.arc(tx,ty,10,0,Math.PI*2);context.fill();context.stroke();
      context.beginPath();context.moveTo(tx-16,ty);context.lineTo(tx+16,ty);context.moveTo(tx,ty-16);context.lineTo(tx,ty+16);context.stroke();
      if(selectedTarget.yaw_rad!==undefined) {
        const heading=shown(selectedTarget.x_m,selectedTarget.y_m,selectedTarget.yaw_rad).yaw;
        context.save();context.translate(tx,ty);context.rotate(-heading);context.strokeStyle=palette.heading;context.fillStyle=palette.heading;
        context.beginPath();context.moveTo(0,0);context.lineTo(31,0);context.stroke();
        context.beginPath();context.moveTo(31,0);context.lineTo(22,-5);context.lineTo(22,5);context.closePath();context.fill();context.restore();
      }

    }
    if(showRobot && displayPose) {
      const [x,y]=project(displayPose.x,displayPose.y);
      // Physical outer envelope, including wheels: X forward 0.70 m, Y left 0.55 m.
      const length=0.70*camera.scale,width=0.55*camera.scale;
      context.save();context.translate(x,y);context.rotate(-displayPose.yaw);
      context.globalAlpha=odomFresh?1:.4;
      context.fillStyle=palette.wheel;context.fillRect(-length*.35,-width/2,length*.6,width*.13);context.fillRect(-length*.35,width*.37,length*.6,width*.13);
      context.fillStyle=palette.car;context.strokeStyle=palette.carStroke;context.lineWidth=2;context.beginPath();
      context.roundRect(-length/2,-width*.36,length,width*.72,Math.min(length*.15,width*.18));context.fill();context.stroke();
      context.fillStyle=palette.carArrow;context.beginPath();context.moveTo(length*.30,0);context.lineTo(-length*.03,-width*.16);context.lineTo(-length*.03,width*.16);context.closePath();context.fill();
      context.restore();
    }
    if(mapFrameActive())window.TulayH7?.renderOverlay(context,project);
  } finally {
    context.restore();
  }
  byId('mapScale').textContent='网格 '+step+' m';
  byId('snapGrid').textContent=gridSnap?'网格吸附：开（'+step+' m）':'网格吸附：关';
  if(animating && typeof requestAnimationFrame==='function')drawMap();
}
new ResizeObserver(resizeMap).observe(byId('mapContainer'));
const rotateDriveMap=byId('rotateDriveMap');
rotateDriveMap.addEventListener('click',()=>{
  mapQuarterTurns=(mapQuarterTurns+1)%4;
  dragging=null;
  const label='顺时针旋转地图 90°（当前 '+mapQuarterTurns*90+'°）';
  rotateDriveMap.title=label;
  rotateDriveMap.setAttribute('aria-label',label);
  drawMap();
});
byId('zoomIn').addEventListener('click',()=>{camera.fitted=false;camera.scale=Math.min(800,camera.scale*1.4);drawMap();});
byId('zoomOut').addEventListener('click',()=>{camera.fitted=false;camera.scale=Math.max(10,camera.scale/1.4);drawMap();});
byId('centerMap').addEventListener('click',()=>{if(!mapControlAllowed()){window.TulayNavigation?.fit();return;}camera.follow=true;camera.fitted=false;const p=driveDisplayPose(window.TulayDriveMap.view());if(p){camera.x=p.x;camera.y=p.y;}drawMap();});
function fitTrail(maxScale = 500) {
  const shown=displayedTrail();
  if(!shown.length)return;
  const xs=shown.map(p=>p.x),ys=shown.map(p=>p.y);
  const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
  const rect=canvas.getBoundingClientRect();
  const bounds=mapViewport(rect.width,rect.height);
  if(bounds.width<100 || bounds.height<100)return;
  camera.x=(minX+maxX)/2;camera.y=(minY+maxY)/2;camera.follow=false;
  camera.scale=Math.min(maxScale,Math.max(10,Math.min((bounds.width-100)/Math.max(1,maxX-minX),(bounds.height-100)/Math.max(1,maxY-minY))));
}
byId('fitMap').addEventListener('click',()=>{if(!mapControlAllowed()){window.TulayNavigation?.fit();return;}camera.fitted=true;fitTrail();drawMap();});
byId('clearTrail').addEventListener('click',()=>clearDisplay());
byId('setOrigin').addEventListener('click',()=>clearDisplay(true));
byId('restoreOdom').addEventListener('click',()=>{
  displayOrigin=null;distanceOffset=0;distanceCleared=false;camera.follow=true;camera.fitted=false;animatedDrivePose=null;
  paintOdometry();drawMap();toast('已恢复底盘 odom 坐标和累计距离；已清空的显示轨迹不会恢复');
});
function gridStep() {
  return [0.1,0.2,0.5,1,2,5,10,20,50,100].find(s=>s*camera.scale>=35) || 100;
}
function updateRouteControls() {
  window.TulayMapManager?.refreshControls();
}
byId('snapGrid').addEventListener('click',()=>{
  gridSnap=!gridSnap;byId('snapGrid').setAttribute('aria-pressed',String(gridSnap));drawMap();
});
byId('editRoute').addEventListener('click',()=>window.TulayMapManager?.setPicking(!window.TulayMapManager.picking));
byId('undoRoute').addEventListener('click',()=>window.TulayMapManager?.undoStep());
byId('clearRoute').addEventListener('click',()=>window.TulayMapManager?.clearSteps());
function updateGoalHeadingControls() {
  const running=Boolean(active || window.TulayH7?.activeJob),fixed=byId('goalHeadingMode').value==='fixed';
  const editable=window.TulayMapManager?.editable?.()===true;
  byId('goalHeadingMode').disabled=localPreview || running || !editable;
  byId('goalYaw').disabled=localPreview || running || !fixed || !editable;
  byId('useCurrentHeading').disabled=localPreview || running || !window.TulayDriveMap?.view?.().currentPose?.() || !editable;
  byId('goalHeadingHint').textContent=fixed?'新导航点采用填写的角度，已有点可单独编辑。':byId('goalHeadingMode').value==='none'?'新导航点只要求到达位置，不限定最终朝向。':'新导航点采用当前显示的车头朝向。';
  byId('mapGoalHint').textContent=window.TulayMapManager?.picking?'点击地图按顺序添加导航点':'拖动平移 · 滚轮缩放';
}
byId('goalHeadingMode').addEventListener('change',updateGoalHeadingControls);
byId('useCurrentHeading').addEventListener('click',()=>{
  const p=window.TulayDriveMap?.view?.().currentPose?.();
  if(!p){toast('请等待有效的地图车头朝向');return;}
  byId('goalHeadingMode').value='fixed';byId('goalYaw').value=number(p.yaw*180/Math.PI,1);
  updateGoalHeadingControls();toast('已填入当前地图朝向');
});
byId('mapGoalToggle').addEventListener('click',()=>window.TulayMapManager?.setPicking(!window.TulayMapManager.picking));
function displayPointFromCanvas(clientX,clientY) {
  const bounds=canvas.getBoundingClientRect();
  const [dx,dy]=mapPointerOffset(clientX-bounds.left-bounds.width/2,clientY-bounds.top-bounds.height/2);
  let x=camera.x+dx/camera.scale;
  let y=camera.y-dy/camera.scale;
  if(gridSnap){const step=gridStep();x=Math.round(x/step)*step;y=Math.round(y/step)*step;}
  return {x,y};
}
canvas.addEventListener('pointerdown',event=>{
  if(event.button!==0)return;
  dragging={x:event.clientX,y:event.clientY,cx:camera.x,cy:camera.y,moved:false,initial:Boolean(window.TulayH7?.pickingInitial || window.TulayNavigation?.pickingAlignment),displayAlignment:Boolean(window.TulayNavigation?.pickingAlignment)};
  canvas.setPointerCapture(event.pointerId);
});
canvas.addEventListener('pointermove',event=>{
  if(!dragging)return;
  if(Math.hypot(event.clientX-dragging.x,event.clientY-dragging.y)>6)dragging.moved=true;
  if(dragging.initial)return;
  if(dragging.moved){
    const [dx,dy]=mapPointerOffset(event.clientX-dragging.x,event.clientY-dragging.y);
    camera.follow=false;camera.fitted=false;
    camera.x=dragging.cx-dx/camera.scale;camera.y=dragging.cy+dy/camera.scale;
    drawMap();
  }
});
canvas.addEventListener('pointerup',async event=>{
  const press=dragging;dragging=null;
  if(!press)return;
  if(press.initial){
    if(!press.moved && !press.displayAlignment){
      const start=displayPointFromCanvas(press.x,press.y),text=byId('initialPoseYaw').value.trim();
      const yaw=text!==''?Number(text)*Math.PI/180:window.TulayNavigation?.value?.pose?.yaw_rad ?? 0;
      if(!Number.isFinite(yaw) || Math.abs(yaw)>Math.PI){toast('请填写 -180 至 180 度朝向后重新选点');return;}
      window.TulayH7?.setInitial(start,yaw);return;
    }
    if(!press.moved){toast('请从小车实际位置按住拖向车头方向');return;}
    const start=displayPointFromCanvas(press.x,press.y),end=displayPointFromCanvas(event.clientX,event.clientY);
    if(Math.hypot(end.x-start.x,end.y-start.y)<.001){toast('拖动方向太短，请关闭网格吸附或拖长一些');return;}
    const yaw=Math.atan2(end.y-start.y,end.x-start.x);
    if(press.displayAlignment)window.TulayNavigation?.setDisplayAlignment(start,yaw);else window.TulayH7?.setInitial(start,yaw);return;
  }
  if(press.moved)return;
  const clicked=displayPointFromCanvas(event.clientX,event.clientY),manager=window.TulayMapManager;
  if(controlMode==='point' && manualPointPicking){manualPointTarget(clicked);return;}
  if(!manager?.picking){
    if(mapFrameActive() && manager?.mapOnDrive() && manager.selectAt?.(clicked,camera.scale))return;
    const label=byId('navCursor');if(label)label.textContent=(mapFrameActive()?'地图':'里程计')+'：X '+clicked.x.toFixed(3)+' m，Y '+clicked.y.toFixed(3)+' m';return;
  }
  if(!mapFrameActive() || !manager.mapOnDrive()){toast('请先打开保存地图');return;}
  try{
    const yaw=manager.newPointYaw();
    await manager.addDrivePoint({x_m:clicked.x,y_m:clicked.y,yaw_rad:yaw});
  }catch(error){toast(error.message);}
});
canvas.addEventListener('pointercancel',()=>{dragging=null;});
canvas.addEventListener('wheel',event=>{event.preventDefault();camera.scale=Math.min(800,Math.max(10,camera.scale*Math.exp(-event.deltaY*0.001)));drawMap();},{passive:false});

function openLocalPreview() {
  document.body.classList.add('local-preview');
  byId('loginView').classList.add('hidden');
  byId('appView').classList.remove('hidden');
  byId('previewBanner').classList.remove('hidden');
  byId('logoutButton').classList.add('hidden');
  for(const element of document.querySelectorAll('.header-actions button, .controls button:not([data-close-viewer-panel]), .controls input')) {
    element.disabled=true;
    element.title='本地只读预览，请连接小车控制台后使用';
  }
  byId('connectionDot').className='dot warn';
  byId('connectionLabel').textContent='本地预览 · 未连接实车';
  byId('statePill').textContent='本地预览';
  byId('modeLabel').textContent='界面示意';
  byId('mapEmpty').textContent='小车外形示意 · 尚未读取实车位置';
  byId('feedbackLabel').textContent='未连接实车';
  byId('ownerLabel').textContent='只读预览';
  byId('controlLabel').textContent='遥控不可用';
  byId('limitLabel').textContent='当前数值仅为界面初始值；登录小车后读取实际限值。';
  byId('healthDot').className='dot warn';
  byId('reasonLabel').textContent='请连接 NORCO-CAR Wi-Fi，再打开小车控制台读取实时数据';
  byId('updateLabel').textContent='无实车数据';
  resizeMap();
}

(async()=>{
  if(localPreview) {openLocalPreview();return;}
  try {openApp(await api('/api/session'));}catch(_){}
  poll();
})();
