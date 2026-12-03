'use strict';
window.TulayTaskLog={
  runs:[],cursor:null,selected:null,serial:0,timer:null,refreshing:false,
  labels:{PENDING:'等待受理',RUNNING:'处理中',GOAL_PENDING:'等待导航接受',EXECUTING:'导航中',ARRIVED:'已到达',SETTLING:'到点停车',WAITING_TIME:'定时停留',WAITING_OPERATOR:'等待人工继续',CONTINUING:'已人工放行',CANCELING:'正在取消',SUCCEEDED:'已完成',CANCELED:'已取消',ABORTED:'已中止',FAILED:'失败',REJECTED:'未受理'},
  byId(id){return document.getElementById(id);},
  isOpen(){return Boolean(this.byId('navigationLogDialog').open);},
  time(value){return Number.isFinite(value)?new Date(value*1000).toLocaleString('zh-CN',{hour12:false}):'--';},
  async attempt(fn){try{return await fn();}catch(error){this.byId('navLogError').textContent=error.message;return null;}},
  async open(){
    if(window.TulayDriveMap?.motionActive?.())stopHeld();
    const dialog=this.byId('navigationLogDialog');
    if(!dialog.open){if(dialog.showModal)dialog.showModal();else dialog.open=true;}
    this.byId('navLogError').textContent='';
    clearInterval(this.timer);this.timer=setInterval(()=>{if(this.isOpen() && !document.hidden){if(typeof authenticated!=='undefined' && !authenticated){this.close();return;}this.attempt(()=>this.refreshDetails());}},2000);
    await this.attempt(()=>this.loadHistory(false));
  },
  close(){
    clearInterval(this.timer);this.timer=null;this.serial++;
    const dialog=this.byId('navigationLogDialog');if(dialog.close)dialog.close();else dialog.open=false;
  },
  async loadHistory(more=false){
    const serial=++this.serial,cursor=more?this.cursor:null;
    let value;
    try{
      value=await api('/api/v1/navigation/runs?limit=20'+(cursor?'&cursor='+encodeURIComponent(cursor):''),null,{timeoutMs:4000,priority:'low'});
    }catch(error){
      if(serial!==this.serial || !this.isOpen())return;
      this.historyError='任务列表：'+error.message;
      await this.refreshDetails();
      return;
    }
    if(serial!==this.serial || !this.isOpen())return;
    this.historyError='';
    const previous=this.selected,rows=more?[...this.runs,...(value.runs || [])]:(value.runs || []);
    this.runs=[...new Map(rows.map(row=>[row.job_id,row])).values()];this.cursor=value.next_cursor;
    this.byId('moreNavigationRuns').disabled=!this.cursor;
    const select=this.byId('navRunSelect');select.replaceChildren();
    for(const row of this.runs){const option=document.createElement('option');option.value=row.job_id;option.textContent=this.time(row.created_at)+' · '+(row.task_name || '旧导航记录')+' · '+(this.labels[row.state] || row.state);select.append(option);}
    const active=window.TulayH7?.activeJob;
    this.selected=this.runs.some(row=>row.job_id===previous)?previous:this.runs.some(row=>row.job_id===active)?active:this.runs[0]?.job_id || null;
    if(this.selected)select.value=this.selected;
    else{const option=document.createElement('option');option.value='';option.textContent='尚无导航执行记录';select.append(option);}
    this.byId('navLogError').textContent='';await this.refreshDetails();
  },
  async refreshDetails(){
    if(this.refreshing || !this.isOpen())return;
    this.refreshing=true;const selected=this.selected,serial=this.serial;
    try{
      const requests=[api('/api/v1/navigation/log',null,{timeoutMs:4000,priority:'low'})];
      if(selected)requests.push(api('/api/v1/navigation/runs/'+selected,null,{timeoutMs:4000,priority:'low'}));
      const values=await Promise.allSettled(requests);
      if(serial!==this.serial || !this.isOpen() || selected!==this.selected)return;
      const errors=this.historyError?[this.historyError]:[];
      if(values[0].status==='fulfilled'){
        const log=values[0].value;this.byId('navRawLog').textContent=log.text || '日志为空';
        this.byId('navRawLogSource').textContent=(log.source || '')+(log.truncated?' · 最近片段':'');
      }else errors.push('运行日志：'+values[0].reason.message);
      if(selected && values[1].status==='fulfilled')this.renderRun(values[1].value);
      else if(selected)errors.push('任务记录：'+values[1].reason.message);
      else{
        this.byId('navRunSummary').textContent=window.TulayH7?.jobView?.reason || '尚无导航执行记录。导航启动失败时，可查看右侧运行日志。';
        this.byId('navRunEvents').replaceChildren();this.byId('navRunEventsHint').textContent='';
      }
      this.byId('navLogError').textContent=errors.join('\n');
    }finally{this.refreshing=false;if(this.isOpen() && (serial!==this.serial || selected!==this.selected))this.attempt(()=>this.refreshDetails());}
  },
  renderRun(detail){
    const job=detail.job,context=job.stop_context;
    const lines=['任务：'+(job.task_name || '旧导航记录'),'状态：'+(this.labels[job.state] || job.state),
      '地图：'+(job.map_name || job.map_id || '--')+' · 版本 '+(job.map_revision ?? '--'),
      '进度：第 '+(job.lap || 0)+' 轮 · 第 '+(job.point_index || 0)+'/'+(job.point_count || job.plan?.length || 0)+' 点'+(job.target_name?' · '+job.target_name:''),
      '开始：'+this.time(job.started_at || job.created_at),'结束：'+this.time(job.finished_at),'结果／停止原因：'+(job.reason || '尚未结束')];
    if(job.state==='WAITING_TIME')lines.push('停留剩余：'+Math.ceil(job.wait_remaining_s || 0)+' 秒');
    if(job.state==='WAITING_OPERATOR')lines.push('等待人工继续；请使用持有任务监督的页面放行。');
    if(context?.code)lines.push('停止代码：'+context.code);
    if(context?.base)lines.push('底盘：'+(context.base.state || '--')+' · '+(context.base.reason || context.base.communication_error || '--'));
    this.byId('navRunSummary').textContent=lines.join('\n');
    const list=this.byId('navRunEvents');list.replaceChildren();
    for(const event of detail.events || []){const li=document.createElement('li');li.textContent=this.time(event.at_s)+' · '+(this.labels[event.state] || event.state)+(event.point_index?' · 第'+event.point_index+'点':'')+(event.target_name?' '+event.target_name:'')+(event.reason?' · '+event.reason:'');list.append(li);}
    this.byId('navRunEventsHint').textContent=detail.events_truncated?'显示最近200条事件；较早事件未在本窗口展示。':detail.events?.length?'任务关键事件已持久化。':'此记录未保存分步事件，可查看结果和停止原因。';
  },
  onJob(job){
    if(!this.isOpen() || this.selected!==job.job_id)return;
    // The regular task watcher updates status; event/log polling remains bounded.
    const text=this.byId('navRunSummary');if(job.reason && !text.textContent.includes(job.reason))text.textContent+='\n最新：'+(this.labels[job.state] || job.state)+' · '+job.reason;
  },
  setup(){
    this.byId('openNavigationLog').addEventListener('click',()=>this.open());
    this.byId('closeNavigationLog').addEventListener('click',()=>this.close());
    this.byId('refreshNavigationLog').addEventListener('click',()=>this.attempt(()=>this.loadHistory(false)));
    this.byId('moreNavigationRuns').addEventListener('click',()=>this.attempt(()=>this.loadHistory(true)));
    this.byId('navRunSelect').addEventListener('change',()=>{this.selected=this.byId('navRunSelect').value || null;this.serial++;this.byId('navRunSummary').textContent='正在读取所选记录…';this.attempt(()=>this.refreshDetails());});
    this.byId('navLogStop').addEventListener('click',()=>this.byId('stopButton').click());
    const dialog=this.byId('navigationLogDialog');dialog.addEventListener('close',()=>{clearInterval(this.timer);this.timer=null;this.serial++;});
    dialog.addEventListener('keydown',event=>{if(['arrowup','arrowdown','arrowleft','arrowright','w','a','s','d','q','c'].includes(event.key.toLowerCase()))event.stopPropagation();});
  }
};
window.TulayTaskLog.setup();
