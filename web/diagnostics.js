'use strict';
window.TulayDiagnostics={
  view:null,timer:null,busy:false,epoch:0,feedbackFrames:[],lastStamp:null,
  show(view){
    clearInterval(this.timer);this.timer=null;this.epoch++;this.view=view;
    const wifi=document.getElementById('routerWifiLive');
    if(wifi && view!=='network')wifi.replaceChildren();
    if(!['diagnostics','network'].includes(view))return;
    const epoch=this.epoch;
    this.poll(epoch);
    this.timer=setInterval(()=>this.poll(epoch),view==='diagnostics'?1000:15000);
  },
  async poll(epoch){
    if(epoch!==this.epoch || this.busy || document.hidden || typeof authenticated==='undefined' || !authenticated)return;
    this.busy=true;
    try{
      const path=this.view==='diagnostics'?'/api/v1/diagnostics/status':'/api/v1/network/router-wifi';
      const value=await api(path,null,{timeoutMs:1800,priority:'low',cache:'no-store'});
      if(epoch!==this.epoch || document.hidden || !authenticated)return;
      if(this.view==='diagnostics')this.render(value);else this.renderWifi(value);
    }catch(_){
      if(epoch!==this.epoch)return;
      if(this.view==='diagnostics'){
        this.render({available:false});
        document.getElementById('runtimeDiagnosticUpdated').textContent='运行状态读取失败，等待新数据';
      }else this.renderWifi({available:false});
    }finally{this.busy=false;}
  },
  age(value){return Number.isFinite(value)?Math.max(0,Math.round(value*1000))+' ms':'未知';},
  feedback(status){
    const now=performance.now(),stamp=status.feedback_stamp_ns,age=status.feedback_age_s;
    const previous=this.feedbackFrames.at(-1);
    if(previous && (now-previous.at>1000 || (Number.isFinite(stamp) && stamp<previous.stamp)))this.feedbackFrames=[];
    if(Number.isFinite(stamp) && stamp!==this.lastStamp){
      this.lastStamp=stamp;this.feedbackFrames.push({at:now,stamp});
    }
    this.feedbackFrames=this.feedbackFrames.filter(row=>now-row.at<=60000).slice(-650);
    const gaps=[];
    for(let i=1;i<this.feedbackFrames.length;i++){
      const delta=(this.feedbackFrames[i].stamp-this.feedbackFrames[i-1].stamp)/1000000;
      if(delta>0)gaps.push(delta);
    }
    const recent=gaps.slice(-20),period=recent.length?recent.reduce((a,b)=>a+b,0)/recent.length:null;
    const fresh=Number.isFinite(age) && age<=.3 && age>=0;
    const label=document.getElementById('diagnosticFeedback');
    label.textContent=!Number.isFinite(age)?'无有效反馈':fresh?'正常'+(period?' · 约 '+(1000/period).toFixed(1)+' Hz':''):'反馈延迟';
    label.dataset.state=fresh?'ok':'warning';
    document.getElementById('diagnosticFeedbackDetail').textContent='当前距上次反馈 '+this.age(age)+' · 近一分钟观测最大间隔 '+(gaps.length?Math.round(Math.max(...gaps))+' ms':'等待采样');
  },
  render(value){
    const host=document.getElementById('runtimeDiagnosticCards');host.replaceChildren();
    const add=(title,state,headline,lines)=>{
      const card=document.createElement('article');card.dataset.state=state;
      const label=document.createElement('h4');label.textContent=title;
      const strong=document.createElement('strong');strong.textContent=headline;
      const detail=document.createElement('p');detail.textContent=lines.join(' · ');
      card.append(label,strong,detail);
      host.append(card);
    };
    if(!value.available){
      for(const label of ['定位','感知','速度保护','控制权','导航'])add(label,'unknown','等待实时数据',[]);
      return;
    }
    const loc=value.localization || {};
    add('定位',loc.available?'ok':'warning',loc.available?'定位可用':'定位数据待检查',
      ['数据年龄 '+this.age(loc.age_s),loc.confirmed?'当前地图位姿已确认':'位姿确认待完成']);
    const sources=value.perception || [];
    add('感知',sources.length===3 && sources.every(row=>row.state==='fresh')?'ok':'warning',
      sources.length===3 && sources.every(row=>row.state==='fresh')?'输入新鲜':'输入待检查',
      sources.map(row=>row.label+' · '+(row.state==='fresh'?'新鲜':'过期或未收到')+' · '+this.age(row.age_s)));
    const speed=value.speed_protection || {};
    const speedNames={passing:'允许通过',slowdown:'减速',stopped:'停车',blocked:'输入失效保护',idle:'待命',unavailable:'等待保护状态',unknown:'状态待确认'};
    const reasons={command_idle_or_stale:'当前无新速度指令',clear:'保护区域无障碍',inputs_unready:'感知输入未就绪',obstacle_in_braking_trajectory:'制动轨迹内有障碍',trajectory_result_stale:'轨迹判定结果过期',trajectory_processing_deadline:'轨迹计算超时',current_base_tf_stale:'车体变换过期',controller_command_idle_or_stale:'导航控制指令空闲或已过期'};
    add('速度保护',['passing','idle'].includes(speed.state)?'ok':'warning',speedNames[speed.state] || '等待保护状态',
      [reasons[speed.reason] || speed.reason || '','状态年龄 '+this.age(speed.age_s)].filter(Boolean));
    const control=value.control || {},modes={navigation:'导航控制',manual:'本网页手动控制',other:'其他控制来源',idle:'空闲'};
    add('控制权','ok',modes[control.mode] || '等待控制状态',[control.owner?'来源 '+control.owner:'暂无控制来源','底盘 '+(control.base_state || '未知')]);
    const nav=value.navigation || {},labels={EXECUTING:'导航中',GOAL_PENDING:'等待目标受理',WAITING_TIME:'到点停留',WAITING_OPERATOR:'等待人工继续',SETTLING:'到点停车',CANCELING:'正在取消'};
    const step=Number.isFinite(nav.point_index)?'第 '+nav.point_index+'/'+(nav.point_count || '?')+' 点'+(nav.target_name?' · '+nav.target_name:''):null;
    add('导航',nav.active_job || nav.ready?'ok':'warning',nav.active_job?(labels[nav.state] || nav.state || '任务执行中'):nav.ready?'导航就绪':'等待导航条件',
      [step,...(nav.reasons || [])].filter(Boolean));
    document.getElementById('runtimeDiagnosticUpdated').textContent='状态更新 '+new Date().toLocaleTimeString();
  },
  renderWifi(value){
    const host=document.getElementById('routerWifiLive');host.replaceChildren();
    const hint=document.getElementById('routerWifiUpdated');
    if(!value.available){host.textContent='当前路由器 Wi-Fi 信息暂不可读取';hint.textContent='等待主控板读取路由器';return;}
    for(const radio of value.radios || []){
      const row=document.createElement('div');row.className='router-wifi-row';
      const name=document.createElement('strong');name.textContent=radio.band+' · '+radio.ssid;
      const field=document.createElement('input');field.type='password';field.readOnly=true;field.value=radio.password;
      field.autocomplete='off';field.setAttribute('aria-label',radio.band+' Wi-Fi 密码');
      const toggle=document.createElement('button');toggle.type='button';toggle.textContent='显示密码';
      toggle.addEventListener('click',()=>{field.type=field.type==='password'?'text':'password';toggle.textContent=field.type==='password'?'显示密码':'隐藏密码';});
      const label=document.createElement('label');label.textContent='密码';label.append(field);
      row.append(name,label,toggle);host.append(row);
    }
    hint.textContent='来自当前路由器 · '+Math.round(value.age_s || 0)+' 秒前更新';
  }
};
document.getElementById('refreshRouterWifi').addEventListener('click',()=>window.TulayDiagnostics.poll(window.TulayDiagnostics.epoch));
