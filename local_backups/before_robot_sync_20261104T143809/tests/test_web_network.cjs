'use strict';
// Exercise the actual network UI handlers with a DOM and HTTP fixture.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('web/app.js','utf8'),html=fs.readFileSync('web/index.html','utf8');
const nodes=new Map(),requests=[];
function element(id='') {return {id,children:[],events:{},value:'',dataset:{},disabled:false,textContent:'',
  replaceChildren(){this.children=[];},append(...children){this.children.push(...children);},
  addEventListener(name,fn){this.events[name]=fn;},querySelector(){return this.button ||= element('submit');}};}
function byId(id){if(!nodes.has(id))nodes.set(id,element(id));return nodes.get(id);}
const state={available:true,observed_at:1,primary_url:'http://192.168.66.1:8080/',
  interfaces:[{name:'eth1',mac:'new-router-mac',role:'wired',addresses:['192.168.20.55']},
    {name:'eth2',mac:'lidar-mac',role:'sensor',addresses:['192.168.1.50']}],
  access:{configurable:true,required_addresses:['192.168.66.1'],current_address:'192.168.66.1',
    listening_addresses:['192.168.66.1'],enabled_addresses:[],enabled_interface_macs:[],port:8080}};
let error='';
const context=vm.createContext({byId,window:{},document:{createElement:()=>element(),querySelectorAll:()=>[]},
  localPreview:false,authenticated:true,networkBusy:false,networkTimer:null,networkAccessDirty:false,networkFormLoaded:false,
  Date,Array,Boolean,clearTimeout(){},setTimeout(){},
  async api(url,data){requests.push({url,data});if(data && error)throw new Error(error);return state;}});
vm.runInContext(source.slice(source.indexOf('function renderNetwork('),source.indexOf("byId('copyNetworkUrl')")),context);
context.value=state;vm.runInContext('renderNetwork(value)',context);
assert.equal(byId('networkAddressFields').disabled,false);
assert.deepEqual(byId('networkAddressChoices').children.map(n=>n.value),['192.168.20.55']);
assert.ok(!byId('networkAccessHint').textContent.includes('腾达'));
assert.ok(html.indexOf('id="reasonLabel"')<html.indexOf('id="taskPanel"'));
assert.equal([...html.matchAll(/id="faultLabel"/g)].length,1);
(async()=>{
  byId('networkNewAddress').value=' 192.168.20.55 ';
  byId('networkAddressForm').events.submit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(JSON.parse(JSON.stringify(requests.find(r=>r.data).data)),{action:'add',address:'192.168.20.55'});
  assert.equal(byId('networkNewAddress').value,'');
  assert.equal(byId('networkAddressForm').querySelector().disabled,false);
  error='该地址不是小车当前接口的 IP';
  await vm.runInContext("saveNetworkAddress('add','192.168.20.99')",context);
  assert.equal(byId('networkAccessSaveHint').textContent,error);
  error='';state.access.enabled_addresses=['192.168.20.55'];
  state.access.listening_addresses.push('192.168.20.55');vm.runInContext('renderNetwork(value)',context);
  const row=byId('networkExplicitAddresses').children[0];assert.ok(row.children[0].textContent.includes('已开放'));
  await row.children[1].events.click();
  assert.equal(requests.filter(r=>r.data).at(-1).data.action,'remove');
  state.access.current_address='192.168.20.55';vm.runInContext('renderNetwork(value)',context);
  assert.equal(byId('networkExplicitAddresses').children[0].children[1].disabled,true);
  console.log(JSON.stringify({passed:7,checks:['local IP choices exclude radar','generic copy','health before tasks once',
    'trimmed address submit and reset','server error displayed','remove handler','current entry protected'],simulated_only:true}));
})().catch(error=>{console.error(error);process.exitCode=1;});
