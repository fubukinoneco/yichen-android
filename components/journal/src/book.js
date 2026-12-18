import {makeViewer} from "./viewer.js";

const kinds={text:"文本",photo:"照片",samsung:"三星笔记",huawei:"华为笔记"};
const states={source_missing:"文件丢失",source_permission_required:"需要重新授权",source_unavailable:"来源暂不可读",
  source_changed:"原件已变化",page_unsupported:"此页格式暂不支持",source_not_found:"需要重新关联原件"};
const resourceLimits=new Set(["render_limits_exceeded","samsung_page_limits","samsung_pdf_limits","huawei_pdf_page_limits"]);
const textApproximation="字体或排版近似；需要原貌时请用三星笔记导出 PDF";
const renderProblems={
  samsung_renderer_timeout:"渲染超时，请重试",samsung_renderer_busy:"渲染程序正忙，请重试",
  samsung_renderer_unavailable:"三星渲染程序不可用",samsung_renderer_failed:"三星渲染程序未完成",
  samsung_render_failed:"未能渲染此页",
};
function unavailable(status,reason){
  if(status!=="page_unsupported")return states[status]||"原页暂不可读";
  const label=resourceLimits.has(reason)?"此页超出渲染资源上限":renderProblems[reason]||states[status];
  return reason?label+" · "+reason:label;
}
const uid=()=>crypto.randomUUID().replaceAll("-","");
export function makeJournalBook({$,call,run,notify,ask,showEditor,open,leave,context,localDate,canRead,canWrite,isBusy,beganEditing}) {
  let book,bookBinding,revision,index=0,epoch=0,editing=null,draftIndex=0,prepared=null,rebind=null,copy=null;
  const importNodes=new Map(), visibleImports=new Set();
  let previewRunning=false;
  const importObserver=typeof IntersectionObserver==="function"?new IntersectionObserver(entries=>{
    for(const {target,isIntersecting} of entries){
      const row=importNodes.get(target.dataset.pageId);
      if(row?.node!==target)continue;
      if(isIntersecting)visibleImports.add(row);else visibleImports.delete(row);
    }
    void previewVisible();
  }):null;
  const options=(el,pages,at)=>{el.replaceChildren(...pages.map((p,i)=>new Option("第 "+(i+1)+" 页",String(i))));el.value=String(at)};
  const page=()=>book?.pages?.[index];
  function screen(name){for(const id of ["library","reader","editor","importer"])$(id).hidden=id!==name;}
  function req(){return {id:book.id,revision,page_id:page().page_id,...(copy?{copy}:{})};}
  const image=region=>call("journal.sources.image",{...req(),...(region?{region}:{}),max_edge:region?2048:1536},bookBinding);
  const viewer=makeViewer({$,info:()=>({index,total:book.pages.length,title:book.title||"无标题日志"}),
    move:delta=>{void run(()=>turn(index+delta))},image,
    fullscreen:on=>call("journal.reader.fullscreen",{active:on}).catch(()=>{}),onClose:()=>{if(book&&!$("reader").hidden)void turn(index);}});
  function missing(status,reason){const node=document.createElement("div");node.className="page-missing";
    const label=document.createElement("span");label.textContent=unavailable(status,reason);node.append(label);
    if(!copy&&["source_missing","source_permission_required","source_changed","source_not_found","source_unavailable"].includes(status)){
      const owner=bookBinding, id=book.id, pageId=page().page_id, rev=revision;
      const button=document.createElement("button");button.textContent="重新关联此页";button.onclick=()=>void run(async()=>{
        if(book?.id===id&&page()?.page_id===pageId&&revision===rev&&bookBinding===owner&&canRead(owner))await pick(true,owner);
      });node.append(button);}
    return node;}
  function controls(){
    const busy=isBusy();
    if(book&&!$("reader").hidden){
      const unavailable=busy||!canRead(bookBinding);
      $("read-prev").disabled=$("full-prev").disabled=unavailable||index<=0;
      $("read-next").disabled=$("full-next").disabled=unavailable||index>=book.pages.length-1;
      $("edit-book").disabled=$("organize").disabled=$("read-page").disabled=$("expand").disabled=unavailable;
      $("edit-book").hidden=!!copy;$("organize").hidden=!!copy;$("draft-options").hidden=!!copy;
    }
    if(!$("editor").hidden){
      const count=editing?.pages.length??1;
      $("add-page").disabled=busy||!!editing&&editing.kind!=="text"||count>=256;
      $("move-left").disabled=busy||!editing||draftIndex===0;
      $("move-right").disabled=busy||!editing||draftIndex>=count-1;
      $("drop-page").disabled=busy||count<=1;
    }
    if(prepared&&!$("importer").hidden){
      const count=prepared.pages.length, readable=canRead(prepared.binding), verify=prepared.uncertain||prepared.saved;
      const canCommit=!busy&&(verify?readable:canWrite(prepared.binding,rebind));
      prepared.pages.forEach((p,i)=>{
        const row=importNodes.get(p.page_id);
        if(!row)return;
        row.buttons.forEach(([button,d])=>{button.disabled=busy||(d===0?count<=1:i+d<0||i+d>=count);});
        if(row.choose){row.choose.disabled=!canCommit;row.choose.textContent=verify?"检查保存状态":"使用此页";}
      });
      $("order").disabled=busy||!readable||!!verify;
      $("import-commit").disabled=!canCommit||count===0;
      $("import-commit").querySelector("span").textContent=verify?"检查保存状态":"保存日志";
      void previewVisible();
    }
  }
  function readMeta(warning=""){
    $("read-meta").textContent=[kinds[book.kind],book.date,copy==="current"?"当前稿":copy==="recovery"?"恢复副本":"",warning].filter(Boolean).join(" · ");
  }
  async function turn(n){
    if(!book||!canRead(bookBinding)||n<0||n>=book.pages.length)return;index=n;
    const token=++epoch, p=page(),isText=book.kind==="text",whole=viewer.active;
    $("read-page").value=String(n);readMeta();controls();
    if(whole){viewer.show(document.createTextNode("读取中…"),0,0,false);controls();}
    else $("read-stage").replaceChildren(document.createTextNode("读取中…"));
    let result;
    try{result=isText?(book.format_version===1&&typeof book.body==="string"?{text:book.body,state:"ready"}:
      await call("journal.entries.read_page",req(),bookBinding)):await image(null);}
    catch(error){result={state:(error.code||error.message||"").split(".").pop()};}
    if(token!==epoch||whole!==viewer.active)return;
    let node,w=0,h=0,warning="";
    if(result.state==="ready"&&isText){node=document.createElement("article");node.className="page-text";node.textContent=result.text;}
    else if(result.state==="ready"&&result.image_url){node=new Image();node.alt="原件第 "+p.source_page+" 页";node.src=result.image_url;
      if(result.warning==="samsung_text_approximation"){warning=textApproximation;readMeta(warning);}
      w=p.width;h=p.height;node.onerror=()=>{if(token!==epoch)return;const warn=missing("source_unavailable");
        readMeta();
        if(whole)viewer.show(warn,0,0,false);else $("read-stage").replaceChildren(warn);};}
    else node=missing(result.state,result.reason||result.limitation);
    if(whole){viewer.show(node,w,h,isText,warning);controls();}
    else { $("read-stage").replaceChildren(node);
      if(node.tagName==="IMG"||node.className==="page-text")node.onclick=()=>{if(!window.getSelection()?.toString())void run(expand);};}
  }
  async function expand(){if(!canRead(bookBinding))return;viewer.enter();await turn(index);}
  async function read(entry,rev,owner,at=0,which=null){if(!canRead(owner))return;bookBinding=owner;copy=which;book={...entry,kind:entry.kind||"text",
    pages:entry.pages?.length?entry.pages:[{page_id:entry.id}]};revision=rev;if(!which)editing=null;screen("reader");
    $("read-title").textContent=entry.title||"无标题日志";$("draft-format").value="docx";$("draft-options").open=false;
    options($("read-page"),book.pages,at);await turn(Math.min(at,book.pages.length-1));}
  function refresh(entry,rev,owner){
    const pageId=page()?.page_id, at=entry.pages?.findIndex(p=>p.page_id===pageId)??-1;
    return read(entry,rev,owner,at<0?index:at);
  }
  $("read-prev").onclick=()=>run(()=>turn(index-1));$("read-next").onclick=()=>run(()=>turn(index+1));
  $("read-page").onchange=()=>run(()=>turn(Number($("read-page").value)));$("expand").onclick=()=>run(expand);
  $("read-back").onclick=()=>run(()=>back());
  $("edit-book").onclick=()=>run(async()=>{if(book&&!copy&&canRead(bookBinding))await edit(book,revision,index,bookBinding);});
  $("organize").onclick=()=>run(async()=>{
    if(!book||copy||!canRead(bookBinding))return;
    const done=await call("journal.entries.organize",{id:book.id,revision,page_ids:book.pages.map(p=>p.page_id),format:$("draft-format").value},bookBinding);
    if(!done.accepted)notify("未能启动整理。日志没有改动。","error");
  });
  function draftBody(){if(editing?.kind==="text"&&!$("body").readOnly){
    const p=editing.pages[draftIndex];if(p){if(!p.fresh&&$("body").value===p.loaded)delete p.body;else p.body=$("body").value;}}}
  function dirtyKey(){if(!editing)return "";
    return JSON.stringify(editing.pages.map((p,i)=>[p.page_id,i===draftIndex&&editing.kind==="text"&&$("body").value!==p.loaded?$("body").value:p.body??null]));}
  function draftShape(){draftBody();return editing&&{revision:editing.revision,pages:editing.pages.map(p=>p.body===undefined?{page_id:p.page_id}:{page_id:p.page_id,body:p.body})};}
  async function editText(draft,n){
    const p=draft.pages[n];
    if(!p)throw Error("mobile.journal.page_unavailable");
    if(draft.kind!=="text")return "";
    if(p.loaded===undefined&&p.body===undefined){
      const result=await call("journal.entries.read_page",{id:draft.id,revision:draft.revision,page_id:p.page_id},draft.binding);
      if(result.state!=="ready"||typeof result.text!=="string")throw Error("mobile.journal.page_unavailable");
      p.loaded=result.text;
    }
    return p.body??p.loaded??"";
  }
  function setEditPage(draft,n,text){
    editing=draft;draftIndex=n;
    options($("edit-page"),draft.pages,n);
    $("body").hidden=$("body-label").hidden=draft.kind!=="text";
    $("body").value=text;controls();
  }
  async function editPage(draft,n){
    // Keep the prior page and its textarea paired until the next page is readable.
    $("edit-page").value=String(draftIndex);
    const text=await editText(draft,n);
    setEditPage(draft,n,text);
  }
  async function edit(entry,rev,at,owner){
    const pages=(entry.pages?.length?entry.pages:[{page_id:entry.id}]).map(v=>({...v}));
    if(typeof entry.body==="string")pages[0].loaded=entry.body;
    const draft={id:entry.id,kind:entry.kind||"text",revision:rev,pages,binding:owner};
    const text=await editText(draft,at);
    showEditor();setEditPage(draft,at,text);beganEditing();
  }
  function startDraft(){
    if(editing)return;
    const c=context();editing={id:c.id,kind:"text",revision:c.revision,binding:c.binding,pages:[{page_id:c.id,loaded:$("body").value,body:$("body").value,fresh:!c.revision}]};draftIndex=0;
  }
  function changePage(delta){
    if(!editing)return;
    const n=draftIndex+delta;if(n<0||n>=editing.pages.length)return;
    draftBody();const pages=[...editing.pages],p=pages.splice(draftIndex,1)[0];
    pages.splice(n,0,p);return editPage({...editing,pages},n);
  }
  $("edit-page").onchange=()=>run(async()=>{
    if(!editing)return;
    const n=Number($("edit-page").value);
    draftBody();await editPage(editing,n);
  });
  async function addPage(){
    if(editing&&(editing.kind!=="text"||editing.pages.length>=256))return;
    startDraft();draftBody();
    const pages=[...editing.pages],n=draftIndex+1;
    pages.splice(n,0,{page_id:uid(),loaded:"",body:"",fresh:true});
    await editPage({...editing,pages},n);
  }
  $("move-left").onclick=()=>run(()=>changePage(-1));$("move-right").onclick=()=>run(()=>changePage(1));
  $("drop-page").onclick=async()=>{
    if(isBusy()||!editing||editing.pages.length<=1)return;
    const draft=editing,n=draftIndex;
    if(!await ask("移除此页？","保存后才会改变日志，不会删除外部原件。","移除"))return;
    await run(async()=>{
      if(editing!==draft||draftIndex!==n)return;
      draftBody();
      const pages=draft.pages.filter((_,i)=>i!==n);
      await editPage({...draft,pages},Math.min(n,pages.length-1));
    });
  };
  function clearPrepared(){
    prepared=null;rebind=null;
    importObserver?.disconnect();visibleImports.clear();importNodes.clear();$("picked").replaceChildren();
  }
  async function previewVisible(){
    if(previewRunning||isBusy()||$("importer").hidden||prepared?.kind!=="photo"||!canRead(prepared.binding))return;
    const row=prepared.pages.map(p=>importNodes.get(p.page_id)).find(row=>{
      if(!visibleImports.has(row)||row.previewStarted)return false;
      const rect=row.node.getBoundingClientRect();
      return rect.bottom>0&&rect.top<window.innerHeight;
    });
    if(!row)return;
    const token=prepared.import_token,id=row.node.dataset.pageId,owner=prepared.binding;
    const live=()=>prepared?.import_token===token&&importNodes.get(id)===row;
    previewRunning=true;row.previewStarted=true;row.preview.textContent="读取中…";
    try{
      const result=await call("journal.sources.image",{import_token:token,page_id:id,max_edge:256},owner);
      if(!live())return;
      if(result.state!=="ready"||!result.image_url){
        row.preview.textContent=states[result.state]||"预览不可用";return;
      }
      const image=new Image();image.alt="";image.src=result.image_url;
      await image.decode();
      if(live()){
        if(canRead(owner))row.preview.replaceChildren(image);
        else {row.previewStarted=false;row.preview.textContent="待预览";}
      }
    }catch(error){
      if(prepared?.import_token===token&&importNodes.get(id)===row){
        if(!canRead(owner)||error.message==="journal_refresh_superseded"){
          row.previewStarted=false;row.preview.textContent="待预览";
        }else{
          const state=(error.code||error.message||"").split(".").pop();
          row.preview.textContent=states[state]||"预览不可用";
        }
      }
    }finally{previewRunning=false;void previewVisible();}
  }
  function moveImport(id,delta){
    if(!prepared||isBusy())return;
    const i=prepared.pages.findIndex(p=>p.page_id===id),n=i+delta,count=prepared.pages.length;
    if(i<0||(delta===0?count<=1:n<0||n>=count))return;
    const [page]=prepared.pages.splice(i,1);
    if(delta)prepared.pages.splice(n,0,page);
    importRows();
  }
  function makeImportRow(id){
    const node=document.createElement("div");node.className="import-row";node.dataset.pageId=id;
    let preview=null;
    if(prepared.kind==="photo"){
      node.classList.add("has-preview");
      preview=document.createElement("span");preview.className="import-preview";
      preview.textContent=importObserver?"待预览":"预览不可用";node.append(preview);
    }
    const description=document.createElement("div");description.className="import-description";
    const name=document.createElement("span"),limitation=document.createElement("small");
    description.append(name,limitation);node.append(description);
    const actions=document.createElement("div");actions.className="import-actions";node.append(actions);
    const buttons=[["↑",-1],["↓",1],["−",0]].map(([label,d])=>{
      const button=document.createElement("button");button.textContent=label;
      button.title=button.ariaLabel=d<0?"前移":d>0?"后移":"从本次导入移除";
      button.onclick=()=>moveImport(id,d);actions.append(button);return [button,d];
    });
    let choose=null;
    if(rebind){
      choose=document.createElement("button");choose.className="import-use-page";choose.textContent="使用此页";
      choose.onclick=()=>run(()=>saveImported(prepared?.pages.find(p=>p.page_id===id)));node.append(choose);
    }
    const row={node,preview,name,limitation,buttons,choose,previewStarted:false};
    importNodes.set(id,row);
    if(preview)importObserver?.observe(node);
    return row;
  }
  function importRows(){
    const list=$("picked"),wanted=new Set(prepared.pages.map(p=>p.page_id));
    for(const [id,row] of importNodes){
      if(wanted.has(id))continue;
      importObserver?.unobserve(row.node);visibleImports.delete(row);row.node.remove();importNodes.delete(id);
    }
    let at=list.firstElementChild;
    prepared.pages.forEach((p,i)=>{
      const row=importNodes.get(p.page_id)||makeImportRow(p.page_id);
      row.name.textContent=(i+1)+". "+(p.filename||"原件")+" · 原页 "+p.source_page;
      row.limitation.hidden=!p.limitation;
      row.limitation.textContent=p.limitation?unavailable("page_unsupported",p.limitation):"";
      if(row.node!==at)list.insertBefore(row.node,at);
      at=row.node.nextElementSibling;
    });
    controls();
  }
  async function pick(replace,owner){
    if(!canRead(owner))return;
    const incoming=await call("journal.sources.pick",{samsung_order:"ink-top"},owner);if(incoming.cancelled)return;
    if(!incoming.import_token||!incoming.pages?.length)throw Error("mobile.journal.source_unavailable");
    if(replace&&incoming.kind!==book.kind){
      if(canRead(owner))await call("journal.sources.discard",{import_token:incoming.import_token},owner);
      throw Error("mobile.journal.source_kind_mismatch");
    }
    if(viewer.active)viewer.close(false);clearPrepared();
    prepared={...incoming,newId:uid(),binding:owner};rebind=replace?{...req(),date:book.date}:null;screen("importer");
    $("order").value="ink-top";$("layer").hidden=incoming.kind!=="samsung";$("import-title").value=replace?book.title:(incoming.pages[0].filename||"日志").replace(/\.[^.]+$/,"");
    $("import-title").readOnly=replace;$("import-commit").hidden=replace;
    $("import-note").textContent=kinds[incoming.kind]+" · "+incoming.pages.length+" 页 · 保留原文件位置";
    importRows();
  }
  $("order").onchange=()=>run(async()=>{if(!prepared||prepared.uncertain||prepared.saved||!canRead(prepared.binding))return;
    const ids=prepared.pages.map(p=>p.page_id);
    const next=await call("journal.sources.order",{import_token:prepared.import_token,samsung_order:$("order").value},prepared.binding);
    const rows=ids.map(id=>next.pages.find(p=>p.page_id===id));if(rows.some(p=>!p))throw Error("mobile.journal.source_changed");
    prepared={...prepared,...next,pages:rows,binding:prepared.binding};importRows();});
  async function saveImported(selected){
    if(!prepared||!prepared.pages.length||rebind&&!selected)return;
    const owner=prepared.binding,id=rebind?rebind.id:prepared.newId, date=rebind?rebind.date:localDate(),title=$("import-title").value.trim();
    if(prepared.uncertain||prepared.saved){
      if(canRead(owner)){await open(id,{owner});clearPrepared();}
      return;
    }
    if(!canWrite(owner,rebind))return;
    let r;try{r=await call("journal.entries.save",{id,date,title,revision:rebind?rebind.revision:null,import_token:prepared.import_token,
      ...(rebind?{replace_page_id:rebind.page_id,import_page_id:selected.page_id}:{pages:prepared.pages.map(({page_id})=>({page_id}))})},owner);}
    catch(e){if(e.outcome_unknown)prepared.uncertain=true;throw e;}
    prepared.saved=true;
    if(r.state!=="saved")notify("文件已写入，但恢复状态需要核对。请勿重复保存。","error");
    if(!canRead(owner))return;
    try {await open(id,{owner});clearPrepared();}
    catch {notify("文件已保存，但尚未读回。请检查保存状态，不要重复提交。","error");}
  }
  $("import-commit").onclick=()=>run(()=>saveImported());$("import-back").onclick=()=>run(()=>back());
  async function back(){if(viewer.active){viewer.close(false);await turn(index);return true;}
    if(prepared){const returning=!!rebind,owner=prepared.binding;
      if(canRead(owner))await call("journal.sources.discard",{import_token:prepared.import_token},owner);
      clearPrepared();
      if(returning){screen("reader");await turn(index);}else await leave();return true;}
    if(!$("reader").hidden){epoch++;if(copy){copy=null;screen("editor");}else await leave();return true;}return false;}
  return {read,refresh,pick,addPage,controls,back,dirtyKey,draftShape,clear(){epoch++;viewer.close(false);book=null;bookBinding=null;clearPrepared();editing=null;copy=null;
    $("body").hidden=$("body-label").hidden=false;options($("edit-page"),[{}],0);},
    get editing(){return editing},get importBinding(){return prepared?.binding;},get readingEntry(){return !!book&&!copy&&!$("reader").hidden;},
    get takesBack(){return viewer.active||!!prepared||!$("reader").hidden;},
    get isText(){return !editing||editing.kind==="text";}};
}
