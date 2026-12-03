'use strict';
window.TulayApiGuide = (() => {
  const byId = id => document.getElementById(id);
  let documentSpec, loading;
  const loginPath = '/api/v1/login';
  function resolve(schema) {
    return schema.$ref?documentSpec.components.schemas[schema.$ref.split('/').pop()]:schema;
  }
  function fields(schema) {
    schema=resolve(schema);
    if(schema.oneOf)return schema.oneOf.map(fields).join('\n或\n');
    return Object.entries(schema.properties || {}).map(([name,field])=>{
      field=resolve(field);
      const notes=[name,(schema.required || []).includes(name)?'必填':'可选',field.type];
      if(field.enum)notes.push(field.enum.join(' / '));
      if(field.minimum!==undefined)notes.push((field.exclusiveMinimum?'> ':'≥ ')+field.minimum);
      if(field.maximum!==undefined)notes.push('≤ '+field.maximum);
      if(field.description)notes.push(field.description);
      return notes.join(' · ');
    }).join('\n');
  }
  function example(schema, key='') {
    if ('example' in schema) return schema.example;
    if (schema.$ref) return example(documentSpec.components.schemas[schema.$ref.split('/').pop()], key);
    if (schema.oneOf) return example(schema.oneOf[0],key);
    if ('default' in schema) return schema.default;
    if (schema.enum) return schema.enum[0];
    const samples = {username:'norco', password:'<网页密码>', csrf:'<登录响应的 csrf>',
      job_id:'job-'+'1'.repeat(32), request_id:'demo-request-001', wait_token:'a'.repeat(32),
      lease:'<申请许可返回的 lease>', token:'<当前 token>', goal_token:'<申请点选许可返回的 goal_token>',
      source_version:'a'.repeat(64),filename:'office.yaml', router_mode:'repeater',router_admin_ip:'192.168.30.1',
      router_name:'车载路由器',router_ssid_24g:'car',router_ssid_5g:'car',interface_macs:['02:00:00:00:00:01'],
      name:'工作台 A',waypoint_ids:['2'.repeat(32)],sequence:0,loops:1,
      linear_mps:0.03,angular_radps:0.12,linear_accel_mps2:0.12,angular_accel_radps2:0.4};
    if (key in samples) return samples[key];
    if (schema.type==='object') {
      const fields=schema.properties || {};
      return Object.fromEntries((schema.required || Object.keys(fields)).map(k=>[k,example(fields[k] || {},k)]));
    }
    if (schema.type==='array') return Array.from({length:Math.max(1,schema.minItems || 0)},()=>example(schema.items || {}));
    if (schema.type==='boolean') return true;
    if (schema.type==='integer') return schema.minimum ?? 1;
    if (schema.type==='number') return schema.minimum ?? 0.1;
    if (schema.pattern?.includes('{32}') || /_id$/.test(key)) return '1'.repeat(32);
    return '<'+(key || '值')+'>';
  }
  function loginCode() {
    return ['import getpass','import requests','',
      'base = '+JSON.stringify(location.origin), 'session = requests.Session()', 'session.trust_env = False',
      'login = session.post(base + "/api/v1/login", json={',
      '    "username": input("网页账号："), "password": getpass.getpass("网页密码：")',
      '}, timeout=5)', 'login.raise_for_status()', 'csrf = login.json()["csrf"]'].join('\n');
  }
  function requestCode(path, method, operation, media) {
    if (path===loginPath) return loginCode();
    const url = path;
    const lines=[];
    for (const p of operation.parameters || []) {
      if (p.in==='path') lines.push(p.name+' = '+JSON.stringify(example(p.schema,p.name))+'  # 换成实际 ID');
    }
    lines.push('url = base + '+(path.includes('{')?'f':'')+JSON.stringify(url));
    let options='';
    if (method==='post') {
      const record=operation.requestBody.content['application/json'];
      const body=record.example || example(record.schema);
      const inputs={...body};delete inputs.csrf;
      lines.push('import json','body = json.loads('+JSON.stringify(JSON.stringify(inputs))+')','body["csrf"] = csrf');
      if ('request_id' in inputs) lines.push('from uuid import uuid4','body["request_id"] = uuid4().hex  # 重试同一次操作时复用此 ID');
      if ('control_epoch' in inputs) lines.push('ready = session.get(base + "/api/v1/navigation/readiness", timeout=5)','ready.raise_for_status()','body["control_epoch"] = ready.json()["control_epoch"]');
      options=', json=body';
    }
    if (media==='text/event-stream') {
      lines.push('with session.get(url, stream=True, timeout=(5, 15)) as response:',
        '    response.raise_for_status()', '    for line in response.iter_lines(decode_unicode=True):',
        '        if line.startswith("data:"): print(line[5:].strip())');
    } else {
      lines.push('response = session.'+method+'(url'+options+', timeout=5)','response.raise_for_status()');
      if (media==='image/png' || media==='application/zip'){
        lines.push('from pathlib import Path','Path("'+(media==='image/png'?'map.png':'map.zip')+'").write_bytes(response.content)');
      } else lines.push('print(response.json())');
    }
    return lines.join('\n');
  }
  function openExample(path,method,op) {
    byId('apiDemoTitle').textContent=method.toUpperCase()+' '+path;
    byId('apiDemoSummary').textContent=[op.summary,op.description].filter(Boolean).join('。');
    const params=(op.parameters || []).map(p=>p.name+' · '+(p.in==='path'?'路径必填':'查询'+(p.required?'必填':'可选'))+' · '+(p.description || p.schema.type));
    byId('apiDemoParams').textContent=params.join('\n');
    byId('apiDemoParams').hidden=!params.length;
    byId('apiDemoSetup').hidden=path===loginPath;
    byId('apiDemoSetup').open=false;
    byId('apiDemoLogin').textContent=loginCode();
    const request=op.requestBody?.content['application/json'];
    byId('apiDemoRequest').hidden=!request;
    byId('apiDemoJson').textContent=request?JSON.stringify(request.example ?? example(request.schema),null,2):'';
    byId('apiDemoFields').textContent=request?fields(request.schema):'';
    byId('apiDemoFieldsPanel').open=false;
    const status=op.responses['202']?'202':'200', [media,record]=Object.entries(op.responses[status].content)[0];
    byId('apiDemoCode').textContent=requestCode(path,method,op,media);
    byId('apiDemoStatus').textContent='响应示例 · HTTP '+status+' · '+media;
    byId('apiDemoResponse').textContent=media==='text/event-stream'?'event: status\ndata: {"sequence":1,"status":{"state":"DISABLED"},"trail":[],"sent_at_ms":1700000000000}\n\n':
      media==='application/json'?JSON.stringify(record.example ?? example(record.schema),null,2):'响应体为'+(media==='image/png'?' PNG 图片':' ZIP 文件')+'字节。';
    byId('apiDemoDialog').showModal();
  }
  function render() {
    const body=byId('apiCatalog'),term=byId('apiFilter').value.trim().toLowerCase();
    const rows=[];
    for(const [path,methods] of Object.entries(documentSpec.paths)){
      for(const [method,op] of Object.entries(methods)){
        if(![method,path,op.summary].join(' ').toLowerCase().includes(term))continue;
        const row=document.createElement('tr');
        for(const value of [method.toUpperCase()+' '+path,op.summary]){
          const cell=row.insertCell();cell.textContent=value;
        }
        const button=document.createElement('button');
        button.type='button';button.textContent='使用示例';button.setAttribute('aria-label',op.summary+'使用示例');
        button.addEventListener('click',()=>openExample(path,method,op));
        row.insertCell().append(button);rows.push(row);
      }
    }
    body.replaceChildren(...rows);
    byId('apiCount').textContent=rows.length+' 个接口操作';
  }
  async function show(){
    if(documentSpec){render();return;}
    if(loading)return;
    loading=true;
    try{
      documentSpec=await api('/api/v1/openapi.json',null,{timeoutMs:5000});
      render();
    }catch(error){byId('apiCount').textContent='接口目录读取失败：'+error.message;}
    finally{loading=false;}
  }
  byId('apiFilter').addEventListener('input',()=>{if(documentSpec)render();});
  byId('apiCatalogReload').addEventListener('click',()=>{documentSpec=null;show();});
  byId('apiDemoClose').addEventListener('click',()=>byId('apiDemoDialog').close());
  byId('apiDemoDialog').addEventListener('keydown',event=>event.stopPropagation());
  return {show};
})();
