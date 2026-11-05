import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {ROOT,VENDOR,ToolkitError,prepareEnvelope} from './toolkit-validation.mjs';
import {normalizeEnvelope,validateEnvelope,renderChart,renderFile,confinedPath} from './toolkit.mjs';

const load=type=>JSON.parse(fs.readFileSync(path.join(ROOT,'examples',type+'.json'),'utf8'));
const mutate=(input,change)=>{const result=structuredClone(input);change(result);return result;};
const cases=[];
const reject=async(name,work,code)=>{
  await assert.rejects(work,error=>error.code===code);cases.push({name,code,ok:true});
};
const native=load('erd'),original=structuredClone(native),line=load('line'),pie=load('pie');
JSON.parse(fs.readFileSync(path.join(ROOT,'toolkit-manifest.json'),'utf8'));
const audit={adapterNormalizationPasses:0,adapterNativeSchemaChecks:0};
const standalone=await prepareEnvelope(native,{audit});
assert.deepEqual(standalone.validation,await validateEnvelope(native));
assert.equal(audit.adapterNormalizationPasses,1);assert.equal(audit.adapterNativeSchemaChecks,1);
cases.push({name:'standalone validation normalizes and checks pinned schema once',ok:true});
const conceptual=mutate(native,input=>input.data.entities.forEach(entity=>delete entity.attributes));
assert.equal((await validateEnvelope(conceptual)).structure.nodes,native.data.entities.length);
cases.push({name:'conceptual ERD permits omitted attributes',ok:true});
await reject('existing FK checks retained',()=>validateEnvelope(mutate(native,input=>{input.data.entities[1].attributes[1].references='reader.absent';})),'graph/foreign-key');
assert((await validateEnvelope(line)).structure.nulls>0);
assert.equal((await validateEnvelope(pie)).structure.total,pie.data.denominator.value);
cases.push({name:'line missingness and declared pie denominator remain valid',ok:true});
await reject('finite chart values remain required',()=>validateEnvelope(mutate(line,input=>{input.data.values[0].y=NaN;})),'input/number');
await reject('pie denominator mismatch remains rejected',()=>validateEnvelope(mutate(pie,input=>{input.data.denominator.value++;})),'chart/pie-total');
for(const [field,value]of [['animation','invalid'],['output',17]]){
  await reject(`invalid authored ${field} is checked before static override`,()=>renderChart(mutate(native,input=>{input.data.meta[field]=value;}),{outDir:'toolkit-streamline-check'}),'native/schema');
}
await reject('nonfinite native value cannot become null during serialization',()=>renderChart(mutate(load('waterfall'),input=>{input.data.spans[0].duration=Infinity;}),{outDir:'toolkit-streamline-check'}),'native/schema');
await reject('brand capture is blocked before native preflight',()=>prepareEnvelope(mutate(load('architecture'),input=>{input.data.components[0].brand='https://example.com';}),{nativeSchemaCheck:()=>assert.fail('brand capture reached native renderer')}),'safety/brand-disabled');
await reject('failed renderer preserves schema diagnostics',()=>prepareEnvelope(mutate(native,input=>{delete input.data.entities;}),{nativeSchemaCheck:()=>{throw new ToolkitError('native/render','simulated native failure');}}),'native/schema');
await reject('failed renderer preserves graph diagnostics',()=>prepareEnvelope(mutate(native,input=>{input.data.relationships[0].to='missing';}),{nativeSchemaCheck:()=>{throw new ToolkitError('native/render','simulated native failure');}}),'graph/missing-reference');
await reject('renderFile retains confined output API',()=>renderFile('examples/line.json',{outDir:'../escape'}),'safety/path-escape');

// Compare the old dispatcher and the direct native entry on identical JSON, then rasterize once.
const scratchParent=confinedPath('.toolkit-scratch');fs.mkdirSync(scratchParent,{recursive:true});
const scratch=fs.mkdtempSync(path.join(scratchParent,'streamline-test-'));confinedPath(scratch,{mustExist:true});
let report;
try{
  const snapshot=path.join(scratch,'native.json'),html=path.join(scratch,'native.html'),meter=path.join(scratch,'native-io.jsonl');
  const candidate=normalizeEnvelope(native).data;candidate.meta.output='native.html';candidate.meta.animation='none';
  fs.writeFileSync(snapshot,JSON.stringify(candidate));
  const nodeOptions=[process.env.NODE_OPTIONS??'',`--require="${path.join(ROOT,'toolkit-io-meter.cjs').replaceAll('\\','/')}"`].filter(Boolean).join(' ');
  const legacy=spawnSync(process.execPath,[path.join(VENDOR,'bin/archify.mjs'),'render',native.type,snapshot,html,'--quality',candidate.meta.quality_profile??'standard'],{cwd:scratch,encoding:'utf8',windowsHide:true,timeout:180000,maxBuffer:8*1024*1024,env:{...process.env,ARCHIFY_UPDATE_CHECK_DISABLED:'1',CHART_TOOLKIT_IO_LOG:meter,NODE_OPTIONS:nodeOptions}});
  assert.equal(legacy.status,0,legacy.error?.message??legacy.stderr);
  const nativeHtml=fs.readFileSync(html,'utf8');
  const svg=nativeHtml.match(/<div class="diagram-container"[\s\S]*?(<svg\b[\s\S]*?<\/svg>)/)?.[1];
  assert(svg&&svg.includes('viewBox=')&&svg.includes('<text')&&svg.includes('<path'));
  const before=fs.readFileSync(meter,'utf8').trim().split('\n').filter(Boolean).map(line=>JSON.parse(line));
  const read=fs.readFileSync;let directHtml,receipt;
  fs.readFileSync=function(file,...args){
    const value=read.call(this,file,...args);
    if(typeof file==='string'&&path.basename(file)==='native.html'&&file!==html)directHtml=value.toString('utf8');
    return value;
  };
  try{receipt=await renderChart(native,{outDir:'toolkit-streamline-check',overwrite:true});}
  finally{fs.readFileSync=read;}
  assert.equal(directHtml,nativeHtml);
  assert.equal(receipt.audit.nativeOuterCliInvocations,0);assert.equal(receipt.audit.nativeRendererInvocations,1);
  assert.equal(receipt.audit.nativeCliInvocations,1);assert.equal(receipt.audit.nativeProcesses,1);
  assert.equal(before.length,2);assert.equal(receipt.audit.adapterNormalizationPasses,1);assert.equal(receipt.audit.adapterNativeSchemaChecks,0);
  assert.equal(receipt.htmlDelivered,false);assert.equal(receipt.audit.modelApiCalls,0);
  assert.equal(receipt.raster.geometry.invalidCoordinates,false);assert.equal(receipt.raster.geometry.overflow,false);
  assert(receipt.raster.pixels.inkRatio>0.001);assert.deepEqual(native,original);
  const readCalls=rows=>rows.reduce((sum,row)=>sum+row.readFileSync+row.readFile+row.promiseReadFile,0);
  const readBytes=rows=>rows.reduce((sum,row)=>sum+row.successfulBytes,0);
  report={ok:true,cases,representativeNative:{type:native.type,nativeHtmlByteEqual:true,svgCharacters:svg.length,png:receipt.png,pixels:receipt.raster.pixels},measuredNativeDispatcherDelta:{before:{nativeNodeProcesses:before.length,outerCliInvocations:1,rendererInvocations:1,observedFsReads:readCalls(before),observedSuccessfulBytes:readBytes(before)},after:{nativeNodeProcesses:receipt.audit.nativeProcesses,outerCliInvocations:receipt.audit.nativeOuterCliInvocations,rendererInvocations:receipt.audit.nativeRendererInvocations,observedFsReads:receipt.audit.nativeFsReadCalls,observedSuccessfulBytes:receipt.audit.nativeSuccessfulBytes}},adapter:{normalizationPasses:receipt.audit.adapterNormalizationPasses,successfulDefaultNativeSchemaRechecks:receipt.audit.adapterNativeSchemaChecks,wrapperObservedFsReads:receipt.audit.wrapperFsReadCalls},scope:'One legacy dispatcher comparison and one actual native PNG render, plus focused contract cases; no fourteen-type rerun. Native bytes cover patched fs calls, not total OS I/O. Internal upstream schema counts are not measured. Historical final-gate artifacts are unchanged.'};
}finally{
  const checked=confinedPath(scratch,{mustExist:true});
  assert.equal(path.dirname(checked),scratchParent);assert(path.basename(checked).startsWith('streamline-test-'));
  fs.rmSync(checked,{recursive:true,force:false});
}
fs.writeFileSync(confinedPath('toolkit-streamline-check/report.json'),JSON.stringify(report,null,2));
console.log(JSON.stringify(report,null,2));
