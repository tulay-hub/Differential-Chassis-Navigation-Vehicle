'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const root=path.resolve(__dirname,'..');
const nodes=new Map();
function element(){
  return {children:[],textContent:'',dataset:{},listeners:{},type:'',
    append(...items){this.children.push(...items);},
    replaceChildren(...items){this.children=[...items];},
    addEventListener(name,fn){this.listeners[name]=fn;},
    setAttribute(){},
  };
}
function byId(id){if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);}
const context={window:{},document:{hidden:false,getElementById:byId,createElement:element},
  performance:{now:()=>100},setInterval:()=>1,clearInterval(){},authenticated:true,console};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(root,'web/diagnostics.js'),'utf8'),context);
const diagnostics=context.window.TulayDiagnostics;
diagnostics.render({available:true,localization:{available:true,age_s:.1,confirmed:true},
  perception:['front','rear','camera'].map(id=>({id,label:id,state:'fresh',age_s:.1})),
  speed_protection:{state:'idle',reason:'command_idle_or_stale',age_s:.1},
  control:{mode:'navigation',base_state:'RUNNING'},
  navigation:{active_job:'job-1',state:'WAITING_OPERATOR',point_index:2,point_count:4,reasons:[]},
});
const cards=byId('runtimeDiagnosticCards').children;
assert.equal(cards.length,5);
assert(cards.every(card=>card.children.length===3),'compact rows retain title, state and details');
assert.equal(cards[2].children[1].textContent,'待命');
assert.match(cards[4].children[2].textContent,/第 2\/4 点/);
diagnostics.render({available:false});
assert.equal(byId('runtimeDiagnosticCards').children.length,5);
assert.equal(byId('runtimeDiagnosticCards').children[0].children[1].textContent,'等待实时数据');

diagnostics.renderWifi({available:true,age_s:2,radios:[
  {band:'2.4GHz',ssid:'car',password:'fixture-only'},
  {band:'5GHz',ssid:'car',password:'fixture-only'},
]});
const wifi=byId('routerWifiLive').children;
assert.equal(wifi.length,2);
const field=wifi[0].children[1].children[0],toggle=wifi[0].children[2];
assert.equal(field.type,'password');
toggle.listeners.click();assert.equal(field.type,'text');
toggle.listeners.click();assert.equal(field.type,'password');
diagnostics.show('drive');
assert.equal(byId('routerWifiLive').children.length,0);
diagnostics.feedback({feedback_age_s:.08,feedback_stamp_ns:1000000000});
diagnostics.feedback({feedback_age_s:.02,feedback_stamp_ns:1100000000});
assert.equal(byId('diagnosticFeedback').textContent,'正常 · 约 10.0 Hz');
assert.match(byId('diagnosticFeedbackDetail').textContent,/观测最大间隔 100 ms/);

const mapContext={window:{devicePixelRatio:1},console};
vm.createContext(mapContext);
const source=fs.readFileSync(path.join(root,'web/map_manager.js'),'utf8').replace('window.TulayMapManager.setup();','');
vm.runInContext(source,mapContext);
const manager=mapContext.window.TulayMapManager;
let bounds={width:0,height:0};
manager.canvas={getBoundingClientRect:()=>bounds};
manager.map={width:1000,height:500,resolution_m:.05,origin:{x_m:1,y_m:2,yaw_rad:Math.PI/2}};
manager.draw=()=>{};
manager.fit();
assert.equal(manager.fitOnResize,true);
bounds={width:800,height:400};
manager.active=true;manager.resize();
assert.equal(manager.fitOnResize,false);
assert(manager.camera.scale*50<=bounds.height-30+1e-6);
assert(manager.camera.scale*25<=bounds.width-30+1e-6);
manager.camera.scale=100;
manager.byId=()=>({value:'pan'});
manager.attempt=()=>{};
manager.activate();
assert(manager.camera.scale<100);
manager.map.width=100000;
manager.fit();
assert(manager.camera.scale<2,'large maps fit without a minimum zoom cropping their edges');
const html=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
assert(!html.includes('实时导航数据状态'));
assert(!html.includes('id="diagnosticNavigationChecks"'));
assert(html.includes('id="systemApiVersion"'),'build information remains available');
console.log('v1.0.1 diagnostics, Wi-Fi, feedback and full-map regression: PASS');
