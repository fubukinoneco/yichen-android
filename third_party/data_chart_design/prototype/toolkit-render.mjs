import path from 'node:path';
import {createRequire} from 'node:module';
import {ASSETS,ToolkitError} from './toolkit-validation.mjs';

const escape=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const labels={architecture:'\u67b6\u6784\u56fe',workflow:'\u6d41\u7a0b\u56fe',sequence:'\u65f6\u5e8f\u56fe',dataflow:'\u6570\u636e\u6d41\u56fe',lifecycle:'\u751f\u547d\u5468\u671f\u56fe',erd:'\u5b9e\u4f53\u5173\u7cfb\u56fe',class:'\u7c7b\u56fe',tree:'\u6811\u56fe',timeline:'\u65f6\u95f4\u7ebf',waterfall:'\u65f6\u95f4\u7011\u5e03\u56fe',mindmap:'\u601d\u7ef4\u5bfc\u56fe',line:'\u6298\u7ebf\u56fe',bar:'\u67f1\u72b6\u56fe',pie:'\u997c\u56fe'};
const css=`html,body{height:auto!important;min-height:0!important;margin:0!important;overflow:visible!important;background:#fff!important}body{display:block!important}#static-artifact{box-sizing:border-box;padding:36px 40px 30px;margin:0;background:#fff;color:#18342d;font:16px/1.65 "Microsoft YaHei",Arial,sans-serif;letter-spacing:0}#static-artifact *{box-sizing:border-box}#static-artifact .artifact-type{margin:0 0 8px;color:#52705f;font:600 13px/1.4 Arial,sans-serif;text-transform:uppercase;letter-spacing:0}#static-artifact h1{margin:0 0 18px;font:650 28px/1.35 "Microsoft YaHei",Arial,sans-serif;color:#17382e;letter-spacing:0;overflow-wrap:anywhere}#static-artifact .caption{padding-bottom:18px;border-bottom:1px solid #cfdbd4;margin-bottom:22px;max-width:1100px}#static-artifact .caption p{margin:6px 0;white-space:pre-wrap;overflow-wrap:anywhere}#static-artifact .caption strong{color:#35614f;font-size:13px;padding-right:12px}#static-artifact #chart-content{position:relative;margin:0;padding:10px 0 18px;overflow:visible!important;max-height:none!important;background:#fff!important;border:0!important;border-radius:0!important;box-shadow:none!important;transform:none!important}#static-artifact #chart-content::before,#static-artifact #chart-content::after{display:none!important}#static-artifact .chart-svg{display:block!important;max-width:none!important;max-height:none!important;min-width:0!important;margin:0 auto!important;transform:none!important;overflow:visible!important}#static-artifact .artifact-meta{margin:20px 0 12px;padding-top:14px;border-top:1px solid #cfdbd4;color:#4d665c;font-size:13px;overflow-wrap:anywhere}#static-artifact table{border-collapse:collapse;margin-top:16px;min-width:480px;max-width:1100px;width:100%;font:14px/1.5 "Microsoft YaHei",Arial,sans-serif;table-layout:fixed}#static-artifact th,#static-artifact td{padding:8px 12px;border-bottom:1px solid #d9e3dd;text-align:left;overflow-wrap:anywhere;vertical-align:top;color:#294b3d}#static-artifact th{background:#eef4ef;font-weight:650}#static-artifact .basis h2{font-size:18px;margin:22px 0 10px}#static-artifact .basis dl{max-width:1100px;margin:0}#static-artifact .basis dt{font-weight:650;margin:16px 0 4px}#static-artifact .basis dd{margin:0 0 5px;padding:0;color:#435e51}#static-artifact .receipt-foot{font:12px/1.5 Arial,sans-serif;color:#76887f;margin:20px 0 0;border-top:1px solid #e0e7e2;padding-top:12px}`;

function header(input) {
  return `<p class="artifact-type">${escape(labels[input.type])} / ${escape(input.id)}</p><h1>${escape(input.title)}</h1><div class="caption">${[['\u6587\u5b57\u539f\u578b',input.prototype],['\u7528\u9014',input.purpose],['\u9002\u7528\u8fb9\u754c',input.limits]].map(([k,v])=>`<p><strong>${k}</strong>${escape(v)}</p>`).join('')}</div>`;
}

function table(type,d) {
  return `<p class="artifact-meta">\u6765\u6e90\uff1a${escape(d.source)} | \u5355\u4f4d\uff1a${escape(d.unit)}${type==='pie'?` | \u5206\u6bcd\uff1a${escape(d.denominator.label)} = ${d.denominator.value}\u3002\u7c7b\u522b\u4e92\u65a5\u4e14\u7a77\u5c3d\u4e3a\u4f5c\u8005\u58f0\u660e\u3002`:''}${type==='line'?' | \u7f3a\u5931\u4fdd\u7559\u4e3a\u672a\u77e5\uff0c\u6298\u7ebf\u4e0d\u8de8\u7a7a\u7f3a\u8fde\u63a5\u3002':''}</p><table><thead><tr><th>${escape(type==='pie'?'\u7c7b\u522b':d.xLabel)}</th><th>${escape(type==='pie'?`\u6570\u503c\uff08${d.unit}\uff09`:d.yLabel)}</th>${type==='pie'?'<th>\u5360\u6bd4</th>':''}</tr></thead><tbody>${d.values.map(row=>`<tr><td>${escape(row.x)}</td><td>${row.y===null?'\u672a\u8bb0\u5f55\uff08\u4e0d\u662f 0\uff09':row.y}</td>${type==='pie'?`<td>${(row.y/d.denominator.value*100).toFixed(1)}%</td>`:''}</tr>`).join('')}</tbody></table>`;
}

function specFor(type,d) {
  const config={font:'Microsoft YaHei',axis:{labelFontSize:15,titleFontSize:16,gridColor:'#dbe5de',labelLimit:300,titleLimit:1000,titlePadding:18,labelPadding:9},legend:{labelFontSize:15,titleFontSize:16,labelLimit:420},view:{stroke:null}};
  const spec={$schema:'https://vega.github.io/schema/vega-lite/v6.json',width:1040,height:460,config,data:{values:d.values}};
  if(type==='pie')return {...spec,mark:{type:'arc',outerRadius:205,stroke:'#fff',strokeWidth:2},encoding:{theta:{field:'y',type:'quantitative',stack:true},color:{field:'x',type:'nominal',title:'\u7c7b\u522b',scale:{range:['#087e8b','#b45424','#386a46','#945a86','#6e710f','#466ab0','#cf7759','#618876']}},order:{field:'y',type:'quantitative',sort:'descending'}}};
  const temporal=type==='line'&&d.xType==='temporal';
  return {...spec,mark:type==='line'?{type:'line',point:{filled:true,size:80},strokeWidth:3,invalid:'break-paths-show-domains',color:'#087e8b'}:{type:'bar',color:'#087e8b'},encoding:{x:{field:'x',type:temporal?'temporal':type==='line'&&d.xType==='quantitative'?'quantitative':type==='line'?'ordinal':'nominal',title:d.xLabel,sort:type==='line'&&d.xType!=='ordinal'?'ascending':null,...(temporal?{scale:{type:'utc'}}:{}),axis:temporal?{format:'%m-%d',...(d.values.length<=12?{values:d.values.map(row=>Date.parse(row.x))}:{tickCount:12})}:{labelAngle:0}},y:{field:'y',type:'quantitative',title:d.yLabel,scale:{zero:true}}}};
}

function basisNotes(root) {
  const rows=[];
  function walk(n){if(n.children.length)rows.push(`<dt>${escape(n.label)} / ${escape(n.basis.type)}</dt><dd>${escape(n.basis.logic)}</dd><dd>${escape(n.basis.why)}</dd>`);n.children.forEach(walk);}
  walk(root);return `<section class="basis"><h2>\u5404\u5c42\u62c6\u89e3\u4f9d\u636e</h2><dl>${rows.join('')}</dl></section>`;
}

function playwright() {
  const location=process.env.CHART_TOOLKIT_PLAYWRIGHT_PACKAGE||new URL('../../../web/package.json', import.meta.url);
  try{return createRequire(location)('playwright');}catch(error){throw new ToolkitError('runtime/playwright','Bundled Playwright is unavailable; set CHART_TOOLKIT_PLAYWRIGHT_PACKAGE to its installed package.json',{cause:error.message});}
}

export async function renderStatic(input,{nativeHtml,readText,screenshotPath,audit}) {
  const trace=stage=>{audit.browserStage=stage;if(process.env.CHART_TOOLKIT_TRACE==='1')process.stderr.write(`[chart-toolkit] ${input.id}: ${stage}\n`);};
  const bounded=async(promise,stage,ms=20000)=>{trace(stage);let timer;try{return await Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(new ToolkitError('render/timeout',`Browser stage timed out: ${stage}`,{timeoutMs:ms})),ms);})]);}finally{clearTimeout(timer);}};
  const {chromium}=playwright();
  trace('launch');
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHART_TOOLKIT_CHROME||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  const errors=[],network=[];
  const context=await browser.newContext({viewport:{width:1440,height:1000},deviceScaleFactor:1.5,colorScheme:'light',reducedMotion:'reduce'});
  const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(20000);page.setDefaultNavigationTimeout(20000);
  await context.route('**/*',route=>{network.push(route.request().url());return route.abort();});
  try{
    let width=1280;
    if(nativeHtml){
      trace('native-dom');
      await page.setContent('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><body></body></html>');
      await page.evaluate(html=>{
        const parsed=new DOMParser().parseFromString(html,'text/html');parsed.querySelectorAll('script').forEach(script=>script.remove());
        document.documentElement.replaceWith(document.importNode(parsed.documentElement,true));
      },nativeHtml);
      const size=await page.evaluate(({header,footer})=>{
        const svg=document.querySelector('.diagram-container > svg');if(!svg)throw new Error('Native document has no primary SVG');
        const vb=svg.viewBox.baseVal;if(!vb.width||!vb.height)throw new Error('Native SVG requires finite dimensions');
        document.documentElement.dataset.theme='light';document.documentElement.dataset.motion='still';
        const article=document.createElement('article');article.id='static-artifact';article.innerHTML=header+'<figure id="chart-content" class="diagram-container"></figure>'+footer;
        article.querySelector('#chart-content').append(svg);svg.classList.add('chart-svg');svg.style.width=vb.width+'px';svg.style.height=vb.height+'px';
        document.body.replaceChildren(article);return {width:vb.width,height:vb.height};
      },{header:header(input),footer:'<p class="receipt-foot">\u56fa\u5b9a\u7248 Archify \u6e32\u67d3\u7ed3\u679c\u7684\u9759\u6001\u6295\u5f71\u3002\u56fe\u4e2d\u4e8b\u5b9e\u4e0e\u4f5c\u8005\u58f0\u660e\u4ecd\u9700\u4eba\u5de5\u6838\u67e5\u3002</p>'});
      if(size.width>3120||size.height>10000)throw new ToolkitError('render/size','Native diagram exceeds the static artifact size budget',size);
      width=Math.max(1280,Math.ceil(size.width)+80);
    }else if(input.type==='mindmap'){
      trace('mindmap-template');
      let template=readText(path.join(ASSETS,'mece-decompose/template.html'));
      const token='const DATA = ',start=template.indexOf(token),end=template.indexOf('\n};',start)+3;
      if(start<0||end<3)throw new ToolkitError('runtime/template','Pinned mindmap template DATA marker changed');
      JSON.parse(template.slice(start+token.length,end-1));
      template=template.slice(0,start)+token+JSON.stringify(input.data).replaceAll('<','\\u003c')+';'+template.slice(end);
      await page.setContent(template,{waitUntil:'load'});
      await page.waitForFunction(()=>document.querySelectorAll('#tree .card').length>0);
      await page.addStyleTag({content:'.card-intro{display:block!important;overflow:visible!important;-webkit-line-clamp:unset!important}.toggle{display:none!important}#tree{padding-right:0!important;transform:none!important;transition:none!important}.card{border-radius:6px!important;box-shadow:none!important}'});
      const size=await page.evaluate(({header,notes})=>{
        setAll(true);const tree=document.querySelector('#tree');const article=document.createElement('article');article.id='static-artifact';
        article.innerHTML=header+'<figure id="chart-content"></figure>'+notes+'<p class="receipt-foot">\u56fa\u5b9a\u7248 MECE \u6a21\u677f\u7684\u9759\u6001\u6295\u5f71\u3002\u5206\u7c7b\u6811\u4e0d\u662f\u8bc1\u660e\u56fe\u3002</p>';
        article.querySelector('#chart-content').append(tree);document.body.replaceChildren(article);redrawLinks();
        return {width:tree.scrollWidth,height:tree.scrollHeight,cards:tree.querySelectorAll('.card').length};
      },{header:header(input),notes:basisNotes(input.data)});
      if(size.width>3120||size.height>9000)throw new ToolkitError('render/size','Mindmap exceeds the static artifact size budget',size);
      width=Math.max(1280,size.width+80);audit.templateInvocations=1;
    }else{
      trace('vega-libraries');
      await page.setContent(`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><body><article id="static-artifact">${header(input)}<figure id="chart-content"><div id="plot"></div></figure>${table(input.type,input.data)}<p class="receipt-foot">\u7ed8\u56fe\u5f15\u64ce\uff1aVega-Lite 6.5.0 / Vega 6.4.0 / Vega-Embed 7.3.0\u3002\u6765\u6e90\u53ef\u9760\u6027\u4e0e\u7c7b\u522b\u542b\u4e49\u9700\u4eba\u5de5\u6838\u67e5\u3002</p></article></body></html>`);
      for(const library of ['vega','vega-lite','vega-embed'])await page.addScriptTag({content:readText(path.join(ASSETS,`charts/${library}.min.js`))});
      await bounded(page.evaluate(async spec=>{const result=await vegaEmbed('#plot',spec,{actions:false,renderer:'svg'});window.__chartView=result.view;},specFor(input.type,input.data)),'vega-compile');
      audit.vegaCompileInvocations=1;audit.browserLibraryScripts=3;
    }
    await page.addStyleTag({content:css});
    await page.setViewportSize({width,height:1000});
    await page.locator('#static-artifact').evaluate((el,w)=>{el.style.width=w+'px';},width);
    await bounded(page.evaluate(async()=>{await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));if(typeof redrawLinks==='function')redrawLinks();}),'font-and-layout',10000);
    const geometry=await page.evaluate(()=>{
      const article=document.querySelector('#static-artifact'),plot=document.querySelector('#chart-content'),a=article.getBoundingClientRect(),p=plot.getBoundingClientRect();
      const svgs=[...plot.querySelectorAll('svg')];
      const invalid=[...plot.querySelectorAll('[x],[y],[width],[height],[d],[points],[transform]')].some(el=>[...el.attributes].some(attr=>/^(x|y|width|height|d|points|transform)$/.test(attr.name)&&/\b(?:NaN|Infinity)\b/.test(attr.value)));
      return {width:Math.ceil(a.width),height:Math.ceil(a.height),plot:{x:p.x-a.x,y:p.y-a.y,width:p.width,height:p.height},svgCount:svgs.length,svgTexts:plot.querySelectorAll('svg text').length,svgShapes:plot.querySelectorAll('svg path,svg rect,svg circle,svg line').length,mindmapCards:plot.querySelectorAll('.card').length,linePathMoveCommands:[...plot.querySelectorAll('.mark-line path')].reduce((s,p)=>s+(p.getAttribute('d')?.match(/M/g)?.length??0),0),invalidCoordinates:invalid,overflow:article.scrollWidth>a.width+1};
    });
    if(input.type==='line'){
      const expected=input.data.values.reduce((s,row,i,rows)=>s+(row.y!==null&&(i===0||rows[i-1].y===null)?1:0),0);
      if(geometry.linePathMoveCommands<expected)throw new ToolkitError('chart/line-gap','Rendered line connects across missing data',{expectedSegments:expected,observedMoveCommands:geometry.linePathMoveCommands});
      geometry.expectedLineSegments=expected;
    }
    if(geometry.height>12000||geometry.overflow||geometry.invalidCoordinates||!geometry.svgCount||(!geometry.svgTexts&&!geometry.mindmapCards)||!geometry.svgShapes)throw new ToolkitError('render/geometry','Artifact is empty, non-finite, overflowing, or oversized',geometry);
    if(errors.length||network.length)throw new ToolkitError('render/browser','Browser reported errors or attempted resource requests',{errors,network});
    trace('screenshot');
    const png=await page.locator('#static-artifact').screenshot({path:screenshotPath,animations:'disabled'});
    const pixels=await bounded(page.evaluate(async({base64,plot,scale})=>{
      const image=new Image();image.src='data:image/png;base64,'+base64;await image.decode();const canvas=document.createElement('canvas');canvas.width=image.width;canvas.height=image.height;
      const ctx=canvas.getContext('2d',{willReadFrequently:true});ctx.drawImage(image,0,0);const p=ctx.getImageData(0,0,image.width,image.height).data;
      let sampled=0,ink=0;const colors=new Set();const x0=Math.max(0,Math.ceil(plot.x*scale)),y0=Math.max(0,Math.ceil(plot.y*scale));
      for(let y=y0;y<Math.min(image.height,(plot.y+plot.height)*scale);y+=4)for(let x=x0;x<Math.min(image.width,(plot.x+plot.width)*scale);x+=4){
        const n=(y*image.width+x)*4;sampled++;if(Math.min(p[n],p[n+1],p[n+2])<220){ink++;colors.add((p[n]>>4)+','+(p[n+1]>>4)+','+(p[n+2]>>4));}
      }
      return {width:image.width,height:image.height,sampled,ink,inkRatio:ink/sampled,quantizedInkColors:colors.size};
    },{base64:png.toString('base64'),plot:geometry.plot,scale:1.5}),'raster-pixels',10000);
    if(pixels.inkRatio<0.001||pixels.quantizedInkColors<3)throw new ToolkitError('render/blank-pixels','Rasterized chart content is blank or nearly blank',pixels);
    audit.browserDocuments=1;audit.browserExternalRequests=network.length;
    trace('complete');
    return {geometry,pixels,browserErrors:errors,externalRequests:network,pngBytes:png.length};
  }finally{await context.close();await browser.close();}
}
