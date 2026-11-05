import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
const root=import.meta.dirname,io={reads:0,bytes:0};
const load=p=>{const s=fs.readFileSync(path.join(root,p),'utf8');io.reads++;io.bytes+=Buffer.byteLength(s);return JSON.parse(s);};
const entry=load('entry.json'),forms=new Map();
const digest=x=>createHash('sha256').update(JSON.stringify(x)).digest('hex');
const id=x=>assert(typeof x==='string'&&/^[a-z][a-z0-9_-]{0,63}$/.test(x),'unsafe instance ID');
const text=(x,k)=>assert(typeof x==='string'&&x.trim()&&x.length<=8000,k+' requires bounded nonempty text');
const formFor=e=>{if(!forms.has(e.id))forms.set(e.id,load(e.form));return forms.get(e.id);};
const render=async(input,options)=>(await import('./toolkit.mjs')).renderChart(input,options);

// One bounded session snapshot replaces duplicated registration files and form copies.
export async function dispatch(req,{renderImpl=render}={}){
 const {action,session}=req;id(session);const before={...io};
 assert(Buffer.byteLength(JSON.stringify(req))<=2*1024*1024,'request too large');
 fs.mkdirSync(path.join(root,'sessions-v2'),{recursive:true});
 const relative='sessions-v2/'+session+'.json',file=path.join(root,relative);
 let state=fs.existsSync(file)?load(relative):null,result;
 const save=()=>fs.writeFileSync(file,JSON.stringify(state));
 if(action==='navigate'){
  assert(!state,'session exists; reuse its stage, do not restart');
  assert(['teaching','explicit_visual_request','persistent_confusion'].includes(req.trigger),'trigger not allowed');
  for(const k of ['need','trigger_evidence','expected_gain'])text(req[k],k);
  if(req.trigger==='persistent_confusion'){assert(Array.isArray(req.prior_explanation_refs)&&req.prior_explanation_refs.length,'prior explanation references required');text(req.confusion_evidence,'confusion evidence');}
  state={version:entry.version,session,stage:1,trigger:req.trigger,evidence:req.trigger_evidence,need:req.need,expected_gain:req.expected_gain};
  result={stage:1,name:entry.name,rules:entry.rules,columns:['id','path','图','用途与适用','不用'],navigation:entry.navigation.map(e=>[e.id,e.path,e.name,e.use,e.avoid]),next:'无需图则exit；否则select。单图只填id和branch；多图另填对象、角度、目的、单图不足原因和逐对差别。'};
 }else{
  assert(state&&state.version===entry.version,'missing or incompatible session');
  if(action==='exit'){
   assert([1,2].includes(state.stage),'cannot exit a submitted session');text(req.reason,'reason');state.stage='exited';result={stage:'exited',charts:0,reason:req.reason};
  }else if(action==='select'){
   assert.equal(state.stage,1);assert(Array.isArray(req.selection)&&req.selection.length&&req.selection.length<=14,'select 1..14 charts or exit');
   const ids=new Set(),selected=[],used=new Map();
   for(const x of req.selection){id(x.id);assert(!ids.has(x.id),'duplicate instance');ids.add(x.id);const e=entry.navigation.find(e=>e.id===x.branch);assert(e,'unknown branch');const f=formFor(e);used.set(e.id,f);selected.push({...x,type:e.type,semantic_keys:Object.keys(f.semanticFields)});}
   if(selected.length>1){
    text(req.single_insufficient,'single chart insufficiency');assert(Array.isArray(req.pairwise),'pairwise reasons required');
    for(const x of selected)for(const k of ['object','angle','purpose'])text(x[k],k);
    for(let i=0;i<selected.length;i++)for(let j=i+1;j<selected.length;j++){
     const a=selected[i],b=selected[j];assert(['object','angle','purpose'].some(k=>a[k].trim()!==b[k].trim()),'duplicate explanatory role');
     const p=req.pairwise.find(p=>p.ids?.length===2&&p.ids.includes(a.id)&&p.ids.includes(b.id));assert(p,'missing pair comparison');text(p.distinction,'pair distinction');
    }
   }
   state.stage=2;state.selection=selected;state.multi=selected.length>1?{single_insufficient:req.single_insufficient,pairwise:req.pairwise}:null;
   result={stage:2,selection:req.selection,registration:entry.registration,forms:[...used.values()],next:'submit登记后固定工具直接执行。返回简短图片回执，不回传整表、不再要求一次render调用；正文仍由主模型解释。'};
  }else if(action==='submit'){
   assert([2,'failed','rendering','completed'].includes(state.stage),'select forms first');
   assert(Array.isArray(req.registrations)&&req.registrations.length===state.selection.length,'one registration per selected figure');
   const seen=new Set();
   const registrations=req.registrations.map(r=>{
    assert(!seen.has(r.id),'duplicate registration');seen.add(r.id);const s=state.selection.find(x=>x.id===r.id);assert(s,'unselected instance');
    for(const k of ['branch','type'])if(r[k]!==undefined)assert.equal(r[k],s[k],'identity mismatch');
    const v={...r,branch:s.branch,type:s.type};
    for(const k of ['object','angle','purpose']){if(s[k]){if(v[k]!==undefined)assert.equal(v[k],s[k],'selected role changed');v[k]=s[k];}}
    for(const k of ['title','note_id','audience','question','prototype','object','angle','purpose','source','limits'])text(v[k],k);
    assert(Number.isInteger(v.note_version)&&v.note_version>0,'note_version positive integer');
    assert(v.data&&typeof v.data==='object'&&!Array.isArray(v.data),'data object required');
    if(!['mindmap','line','bar','pie'].includes(v.type)){
     const e=entry.navigation.find(e=>e.id===v.branch);
     v.data={schema_version:e.nativeSchemaVersion,diagram_type:v.type,...v.data,meta:{title:v.title,locale:'zh-CN',...v.data.meta}};
    }
    for(const k of s.semantic_keys)text(v.semantics?.[k],'semantics.'+k);
    return v;
   });
   const hash=digest(registrations);
   if(state.registration_hash&&state.registration_hash!==hash){
    assert.equal(state.stage,'failed','completed or uncertain submissions are immutable');
    for(const done of state.receipts)assert.equal(digest(registrations.find(r=>r.id===done.id)),digest(state.registrations.find(r=>r.id===done.id)),'cannot change a completed figure during partial repair');
   }
   if(state.stage==='completed')result={...state.result,cached:true};
   else if(state.stage==='rendering')throw Error('interrupted execution: inspect existing receipts before recovery; no blind replay');
   else{
    state.registrations=registrations;state.registration_hash=hash;state.receipts??=[];state.stage='rendering';save();
    for(const r of registrations){
     if(state.receipts.some(x=>x.id===r.id))continue;
     try{const receipt=await renderImpl(r,{outDir:'outputs-v2/'+session});state.receipts.push({id:r.id,png:receipt.png,receipt:receipt.png.replace(/\.png$/,'.receipt.json')});save();}
     catch(e){state.stage='failed';state.failure={id:r.id,code:e.code||'render_failed',message:e.message};save();result={stage:3,status:'failed',completed:state.receipts,error:state.failure,recovery:'可在同一会话修正失败项后再submit，只续未完成图；已成功项不得改动。不确定的既有输出先检查，不覆盖。'};break;}
    }
    if(!result){state.stage='completed';delete state.failure;state.result={stage:3,status:'completed',images:state.receipts};result=state.result;}
   }
  }else throw Error('unknown action; use navigate/select/submit/exit');
 }
 save();
 fs.appendFileSync(path.join(root,'disclosure-v2.jsonl'),JSON.stringify({session,action,stage:state.stage,inputBytes:Buffer.byteLength(JSON.stringify(req)),responseBytes:Buffer.byteLength(JSON.stringify(result)),jsonReads:io.reads-before.reads,jsonReadBytes:io.bytes-before.bytes,registryStartupReadExcluded:true})+'\n');
 return result;
}
if(process.argv[1]&&path.resolve(process.argv[1])===path.resolve(import.meta.filename)){
 try{console.log(JSON.stringify(await dispatch(JSON.parse(fs.readFileSync(0,'utf8')))));}catch(e){console.error(JSON.stringify({ok:false,error:e.message}));process.exitCode=1;}
}
