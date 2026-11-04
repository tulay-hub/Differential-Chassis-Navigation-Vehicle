'use strict';
const localPreview = window.location.protocol === 'file:';
const byId = (id) => document.getElementById(id);
let csrf = '', metadata = null, authenticated = false, active = null, sequence = 0, baseProcess = null;
let settings = {linear_mps:0.02, angular_radps:0.08, linear_accel_mps2:0.12, angular_accel_radps2:0.4};
let points = [], pose = null, canControl = false, toastTimer = null;
let rawOdom = null, displayOrigin = null, distanceOffset = 0, distanceCleared = false, trailFloor = 0, odomFresh = false;
let camera = {x:0,y:0,scale:95,follow:true,fitted:false}, dragging = null;
const driveButtons = [...document.querySelectorAll('[data-drive]')];
const keyActions = {w:'forward',s:'backward',a:'spin_left',d:'spin_right',q:'arc_left',c:'arc_right'};
const stateNames = {DISABLED:'待命 · 未使能',RUNNING:'运行中',STOPPING:'停车确认中',FAULT:'故障锁定',ESTOP:'软件急停锁定',OFFLINE:'底盘离线'};
const number = (value, digits=2) => value === null || value === undefined || !Number.isFinite(Number(value)) ? '--' : Number(value).toFixed(digits);

function toast(message) {
  byId('toast').textContent = message;
  byId('toast').classList.remove('hidden');
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>byId('toast').classList.add('hidden'),4200);
}

async function api(path, data=null, options={}) {
  if(localPreview) throw new Error('本地预览不能连接底盘，请通过小车网址登录');
  const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),1800);
  try {
    const init={credentials:'same-origin',signal:controller.signal,...options};
    if(data!==null) {
      init.method='POST'; init.headers={'Content-Type':'application/json'};
      init.body=JSON.stringify({csrf,...data});
    }
    const response=await fetch(path,init), value=await response.json();
    if(!response.ok) {
      if(response.status===401 && path!=='/api/login') showLogin();
      throw new Error(value.error || '请求失败');
    }
    return value;
  } finally {clearTimeout(timeout);}
}

function showLogin() {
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
  resizeMap();
}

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

function paintHeld() {
  for(const button of driveButtons)button.classList.toggle('pressed',Boolean(active && button.dataset.drive===active.action));
}

function stopHeld(beacon=false) {
  const previous=active;active=null;paintHeld();
  if(previous && previous.lease && csrf) {
    const data={csrf,lease:previous.lease};
    if(beacon && navigator.sendBeacon)
      navigator.sendBeacon('/api/control/release',new Blob([JSON.stringify(data)],{type:'application/json'}));
    else api('/api/control/release',{lease:previous.lease},{keepalive:true}).catch(()=>{});
  }
}

async function startHeld(action, source) {
  if(!canControl || document.hidden) {toast('底盘未就绪、未停稳或被其他来源控制');return;}
  if(active) {active.action=action;active.source=source;paintHeld();return;}
  const state={action,source,lease:null,token:null};active=state;paintHeld();
  try {
    const grant=await api('/api/control/acquire',{});
    if(active!==state || document.hidden) {
      await api('/api/control/release',{lease:grant.lease}).catch(()=>{});
      return;
    }
    Object.assign(state,grant);
    await heartbeat(state);
  } catch(error) {if(active===state){stopHeld();toast(error.message);}}
}

async function heartbeat(state) {
  if(active!==state)return;
  if(document.hidden) {stopHeld();return;}
  try {
    const reply=await api('/api/control/command',{...settings,action:state.action,lease:state.lease,token:state.token});
    if(active!==state)return;
    state.token=reply.token;
    setTimeout(()=>heartbeat(state),70);
  } catch(error) {
    if(active===state){stopHeld();toast(error.message);}
  }
}

async function globalOperation(op) {
  stopHeld();
  try {await api('/api/control/'+op,{});toast(op==='reset'?'复位请求已处理；不会恢复旧动作':op==='estop'?'软件急停已请求，需明确复位':'已请求停车，等待反馈停稳');}
  catch(error){toast(error.message);}
}
byId('stopButton').addEventListener('click',()=>globalOperation('stop'));
byId('padStop').addEventListener('click',()=>globalOperation('stop'));
byId('estopButton').addEventListener('click',()=>globalOperation('estop'));
byId('resetButton').addEventListener('click',()=>globalOperation('reset'));
byId('logoutButton').addEventListener('click',async()=>{
  stopHeld();try{await api('/api/logout',{});}catch(_){}showLogin();
});
for(const button of driveButtons) {
  button.addEventListener('pointerdown',(event)=>{
    event.preventDefault();if(event.button!==0)return;
    button.setPointerCapture(event.pointerId);
    startHeld(button.dataset.drive,'pointer:'+event.pointerId);
  });
  for(const kind of ['pointerup','pointercancel','lostpointercapture'])
    button.addEventListener(kind,()=>stopHeld());
  button.addEventListener('contextmenu',(event)=>event.preventDefault());
}
window.addEventListener('pointerup',()=>{if(active && active.source.startsWith('pointer:'))stopHeld();});
window.addEventListener('blur',()=>stopHeld(true));
window.addEventListener('pagehide',()=>stopHeld(true));
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopHeld(true);});
window.addEventListener('keydown',(event)=>{
  if(!authenticated || ['INPUT','TEXTAREA'].includes(event.target.tagName))return;
  const key=event.key.toLowerCase();
  if(event.code==='Space'){event.preventDefault();globalOperation('stop');return;}
  if(key==='e'){event.preventDefault();if(!event.repeat)globalOperation('estop');return;}
  if(keyActions[key]){event.preventDefault();if(!event.repeat)startHeld(keyActions[key],'key:'+key);}
});
window.addEventListener('keyup',(event)=>{
  if(active && active.source==='key:'+event.key.toLowerCase())stopHeld();
});

// Display-only SE(2) transform. Raw feedback, trail samples and ROS frames stay unchanged.
function displayPosition(x, y, yaw=0) {
  if(!displayOrigin)return {x,y,yaw};
  const dx=x-displayOrigin.x, dy=y-displayOrigin.y;
  const c=Math.cos(displayOrigin.yaw), s=Math.sin(displayOrigin.yaw);
  const angle=yaw-displayOrigin.yaw;
  return {x:c*dx+s*dy,y:-s*dx+c*dy,yaw:Math.atan2(Math.sin(angle),Math.cos(angle))};
}

function paintOdometry() {
  pose=rawOdom ? displayPosition(rawOdom.x_m,rawOdom.y_m,rawOdom.yaw_rad) : null;
  const values={xValue:[pose?.x,'m',3],yValue:[pose?.y,'m',3],
    yawValue:[pose ? pose.yaw*180/Math.PI : undefined,'°',1],
    distanceValue:[rawOdom ? Math.max(0,rawOdom.distance_total_m-distanceOffset) : undefined,'m',3]};
  for(const [id,[value,unit,digits]] of Object.entries(values))byId(id).textContent=number(value,digits)+' '+unit;
  byId('distanceLabel').textContent=distanceCleared ? '清空后累计距离' : '底盘累计距离';
  byId('odomTag').textContent=displayOrigin ? '本页原点' : 'ODOM';
  byId('modeLabel').textContent=displayOrigin ? '本页原点视图' : '里程计视图';
  byId('frameLabel').textContent=displayOrigin ? '本页原点 · ROS odom 保持不变' : 'odom → base_footprint';
  byId('setOrigin').disabled=!odomFresh || !rawOdom;
  byId('clearTrail').disabled=!rawOdom && !points.length;
  byId('restoreOdom').disabled=!displayOrigin && !distanceCleared;
  if(pose && camera.follow){camera.x=pose.x;camera.y=pose.y;}
  else if(camera.fitted)fitTrail();
}

function clearDisplay(setOrigin=false) {
  if(!rawOdom || (setOrigin && !odomFresh)) {toast('请等待新鲜的实车里程计数据');return;}
  if(setOrigin)displayOrigin={x:rawOdom.x_m,y:rawOdom.y_m,yaw:rawOdom.yaw_rad};
  distanceOffset=rawOdom.distance_total_m;distanceCleared=true;
  points=[];trailFloor=sequence;
  camera.follow=true;camera.fitted=false;
  paintOdometry();drawMap();
  toast(setOrigin ? '当前位置和朝向已设为本页原点；轨迹、显示距离已清零，ROS 里程计保持不变' : '已清空本页轨迹和显示距离，坐标保持不变');
}

function render(value) {
  const status=value.status, odom=status.odometry || {}, feedback=status.feedback || {};
  const processChanged=baseProcess!==status.process_id && status.process_id!==undefined;
  if(processChanged) {
    points=[];sequence=0;trailFloor=0;displayOrigin=null;distanceOffset=0;distanceCleared=false;rawOdom=null;
    baseProcess=status.process_id;camera.follow=true;camera.fitted=false;
  }
  const fresh=status.feedback_age_s!==null && status.feedback_age_s<=0.3 && status.web_age_s<=0.5;
  const locked=['FAULT','ESTOP','OFFLINE'].includes(status.state);
  canControl=Boolean(fresh && status.allow_motion && (status.state==='DISABLED' || (status.state==='RUNNING' && value.mine)));
  if(!canControl && active && status.state!=='DISABLED')stopHeld();
  for(const button of driveButtons)button.disabled=!canControl;
  byId('connectionDot').className='dot'+(fresh?'':' bad');
  byId('connectionLabel').textContent=fresh?'实时连接':'反馈过期 / 离线';
  byId('statePill').textContent=stateNames[status.state] || status.state;
  byId('statePill').classList.toggle('bad',locked || !fresh);
  byId('reasonLabel').textContent=status.reason || '--';
  byId('healthDot').className='dot'+(locked || !fresh?' bad':'');
  byId('faultLabel').textContent='故障码 '+(feedback.fault_left_hex || '--')+' / '+(feedback.fault_right_hex || '--');
  byId('feedbackLabel').textContent='反馈 '+number(status.feedback_age_s,3)+' s';
  byId('ownerLabel').textContent=status.owner ? (value.mine?'本网页控制':'其他来源 '+status.owner) : '无控制来源';
  byId('controlLabel').textContent=value.mine?'本网页控制':canControl?'可操作':'等待就绪';
  byId('actualLinear').textContent=number(odom.linear_mps,3);
  byId('actualAngular').textContent=number(odom.angular_radps,3);
  const targets=status.physical_target_rpm || [], speeds=status.physical_feedback_rpm || [];
  byId('leftRpm').textContent=number(targets[0],1)+' / '+number(speeds[0],1)+' RPM';
  byId('rightRpm').textContent=number(targets[1],1)+' / '+number(speeds[1],1)+' RPM';
  byId('leftCurrent').textContent=number(feedback.current_left_A,1);
  byId('rightCurrent').textContent=number(feedback.current_right_A,1);
  byId('voltage').textContent=number(feedback.bus_voltage_V,2);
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
    byId('mapEmpty').classList.add('hidden');
  }
  paintOdometry();drawMap();
}

async function poll() {
  if(authenticated) {
    try {render(await api('/api/status?since='+sequence));}
    catch(error) {
      canControl=false;odomFresh=false;byId('setOrigin').disabled=true;stopHeld();for(const button of driveButtons)button.disabled=true;
      byId('connectionDot').className='dot bad';byId('connectionLabel').textContent='连接中断，停止控制';
    }
  }
  setTimeout(poll,200);
}

const canvas=byId('map'), context=canvas.getContext('2d');
function resizeMap() {
  const bounds=canvas.getBoundingClientRect(), ratio=window.devicePixelRatio || 1;
  canvas.width=Math.max(1,Math.round(bounds.width*ratio));canvas.height=Math.max(1,Math.round(bounds.height*ratio));
  if(camera.fitted)fitTrail();
  drawMap();
}
function drawMap() {
  const ratio=window.devicePixelRatio || 1,w=canvas.width/ratio,h=canvas.height/ratio;
  context.setTransform(ratio,0,0,ratio,0,0);context.clearRect(0,0,w,h);
  const project=(x,y)=>[w/2+(x-camera.x)*camera.scale,h/2-(y-camera.y)*camera.scale];
  const step=[0.1,0.2,0.5,1,2,5,10,20,50,100].find(s=>s*camera.scale>=35) || 100;
  context.lineWidth=1;context.strokeStyle='#dae4e8';
  const left=camera.x-w/2/camera.scale, right=camera.x+w/2/camera.scale;
  const bottom=camera.y-h/2/camera.scale, top=camera.y+h/2/camera.scale;
  context.beginPath();
  for(let x=Math.floor(left/step)*step;x<=right;x+=step){const [sx]=project(x,0);context.moveTo(sx,0);context.lineTo(sx,h);}
  for(let y=Math.floor(bottom/step)*step;y<=top;y+=step){const [,sy]=project(0,y);context.moveTo(0,sy);context.lineTo(w,sy);}
  context.stroke();
  const [ox,oy]=project(0,0);context.strokeStyle='#a3b7bf';context.setLineDash([5,5]);context.beginPath();
  context.moveTo(0,oy);context.lineTo(w,oy);context.moveTo(ox,0);context.lineTo(ox,h);context.stroke();context.setLineDash([]);
  context.fillStyle='#8a9ea5';context.font='10px sans-serif';
  if(ox>=0 && ox<w && oy>=0 && oy<h){context.fillText('0, 0',ox+7,oy+14);}
  context.fillText('+X',w-33,Math.min(h-30,Math.max(75,oy-7)));
  context.fillText('+Y',Math.min(w-50,Math.max(20,ox+7)),75);
  if(points.length) {
    context.lineWidth=2.3;context.strokeStyle='#2caa91';context.lineJoin='round';context.lineCap='round';context.beginPath();
    points.forEach((p,i)=>{const shown=displayPosition(p[1],p[2]);const [x,y]=project(shown.x,shown.y);i?context.lineTo(x,y):context.moveTo(x,y);});context.stroke();
    const first=displayPosition(points[0][1],points[0][2]);const [x,y]=project(first.x,first.y);context.fillStyle='#fff';context.strokeStyle='#2caa91';context.beginPath();context.arc(x,y,4,0,Math.PI*2);context.fill();context.stroke();
  }
  const displayPose=pose || (localPreview ? {x:0,y:0,yaw:0} : null);
  if(displayPose) {
    const [x,y]=project(displayPose.x,displayPose.y);
    context.save();context.translate(x,y);context.rotate(-displayPose.yaw);
    context.fillStyle='#087f7a13';context.beginPath();context.arc(0,0,36,0,Math.PI*2);context.fill();
    context.fillStyle='#2d4f59';context.fillRect(-14,-19,24,5);context.fillRect(-14,14,24,5);
    context.fillStyle='#087f7a';context.strokeStyle='#fff';context.lineWidth=2;context.beginPath();
    context.roundRect(-19,-14,37,28,7);context.fill();context.stroke();
    context.fillStyle='#c3ede4';context.beginPath();context.moveTo(11,0);context.lineTo(-1,-6);context.lineTo(-1,6);context.closePath();context.fill();
    context.restore();
  }
  byId('mapScale').textContent='网格 '+step+' m';
}
new ResizeObserver(resizeMap).observe(byId('mapContainer'));
byId('zoomIn').addEventListener('click',()=>{camera.fitted=false;camera.scale=Math.min(800,camera.scale*1.4);drawMap();});
byId('zoomOut').addEventListener('click',()=>{camera.fitted=false;camera.scale=Math.max(10,camera.scale/1.4);drawMap();});
byId('centerMap').addEventListener('click',()=>{camera.follow=true;camera.fitted=false;if(pose){camera.x=pose.x;camera.y=pose.y;}drawMap();});
function fitTrail() {
  if(!points.length)return;
  const shown=points.map(p=>displayPosition(p[1],p[2]));
  const xs=shown.map(p=>p.x),ys=shown.map(p=>p.y);
  const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
  const bounds=canvas.getBoundingClientRect();
  if(bounds.width<100 || bounds.height<100)return;
  camera.x=(minX+maxX)/2;camera.y=(minY+maxY)/2;camera.follow=false;
  camera.scale=Math.min(500,Math.max(10,Math.min((bounds.width-100)/Math.max(1,maxX-minX),(bounds.height-100)/Math.max(1,maxY-minY))));
}
byId('fitMap').addEventListener('click',()=>{camera.fitted=true;fitTrail();drawMap();});
byId('clearTrail').addEventListener('click',()=>clearDisplay());
byId('setOrigin').addEventListener('click',()=>clearDisplay(true));
byId('restoreOdom').addEventListener('click',()=>{
  displayOrigin=null;distanceOffset=0;distanceCleared=false;camera.follow=true;camera.fitted=false;
  paintOdometry();drawMap();toast('已恢复底盘 odom 坐标和累计距离；已清空的显示轨迹不会恢复');
});
canvas.addEventListener('pointerdown',event=>{dragging={x:event.clientX,y:event.clientY,cx:camera.x,cy:camera.y};camera.follow=false;camera.fitted=false;canvas.setPointerCapture(event.pointerId);});
canvas.addEventListener('pointermove',event=>{if(dragging){camera.x=dragging.cx-(event.clientX-dragging.x)/camera.scale;camera.y=dragging.cy+(event.clientY-dragging.y)/camera.scale;drawMap();}});
canvas.addEventListener('pointerup',()=>{dragging=null;});canvas.addEventListener('pointercancel',()=>{dragging=null;});
canvas.addEventListener('wheel',event=>{event.preventDefault();camera.scale=Math.min(800,Math.max(10,camera.scale*Math.exp(-event.deltaY*0.001)));drawMap();},{passive:false});

function openLocalPreview() {
  document.body.classList.add('local-preview');
  byId('loginView').classList.add('hidden');
  byId('appView').classList.remove('hidden');
  byId('previewBanner').classList.remove('hidden');
  byId('logoutButton').classList.add('hidden');
  for(const element of document.querySelectorAll('.header-actions button, .controls button, .controls input')) {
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
