import fs from 'node:fs';
import {dispatch} from './ability.mjs';
import {renderChart} from './toolkit.mjs';
const call=JSON.parse(fs.readFileSync(0,'utf8'));
try{
 let result;
 if(call.tool==='prototype.data_chart.design_stage')result=await dispatch(call.arguments.request);
 else if(call.tool==='prototype.data_chart.render')result=await renderChart(call.arguments.registration,{outDir:call.arguments.out_dir});
 else throw Error('Unknown local tool; no fallback to arbitrary execution');
 console.log(JSON.stringify({tool:call.tool,result}));
}catch(error){console.error(JSON.stringify({tool:call.tool,error:error.message,code:error.code}));process.exitCode=1;}
