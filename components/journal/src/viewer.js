// View transforms are transient: neither zooming nor panning changes logical pages.
export function makeViewer({$, move, info, image, fullscreen,onClose}) {
  const dialog=$("full"),stage=$("zoom-stage");
  let generation=0, detail=0,timer,scale=1,x=0,y=0,font=19,base=null,measure=null,gesture=null,textPinch=null;
  const fingers=new Map(), clamp=(v,lo,hi)=>Math.min(hi,Math.max(lo,v));
  const pair=points=>{const [a,b=a]=points;return {x:(a.clientX+b.clientX)/2,y:(a.clientY+b.clientY)/2,d:Math.max(1,Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY))}};
  function gestureBase(){gesture=fingers.size?{at:pair([...fingers.values()]),s:scale,x,y}:null}
  function fit(){if(!base||!measure)return;const q=Math.min(stage.clientWidth/measure.w,stage.clientHeight/measure.h);
    const w=measure.w*q*scale,h=measure.h*q*scale;
    x=clamp(x,-Math.max(0,(w-stage.clientWidth)/2),Math.max(0,(w-stage.clientWidth)/2));
    y=clamp(y,-Math.max(0,(h-stage.clientHeight)/2),Math.max(0,(h-stage.clientHeight)/2));
    Object.assign(base.style,{width:w+"px",height:h+"px",left:((stage.clientWidth-w)/2+x)+"px",top:((stage.clientHeight-h)/2+y)+"px"});
  }
  function zoom(s,cx,cy,old={s:scale,x,y},delta={x:0,y:0}) {
    const b=stage.getBoundingClientRect(), nx=cx-b.left-b.width/2,ny=cy-b.top-b.height/2;
    scale=clamp(s,1,8);const q=scale/old.s;x=nx-(nx-old.x)*q+delta.x;y=ny-(ny-old.y)*q+delta.y;
    detail++;stage.querySelector(".tile")?.remove();fit();refine();
  }
  function refine(){clearTimeout(timer);if(!base||scale<1.25||fingers.size)return;
    const id=++detail,frame=generation;
    timer=setTimeout(async()=>{
      if(!dialog.open||!base||frame!==generation||id!==detail||fingers.size)return;
      const a=base.getBoundingClientRect(),b=stage.getBoundingClientRect();
      const box={left:clamp((b.left-a.left)/a.width,0,1),top:clamp((b.top-a.top)/a.height,0,1),
        right:clamp((b.right-a.left)/a.width,0,1),bottom:clamp((b.bottom-a.top)/a.height,0,1)};
      if(box.left>=box.right||box.top>=box.bottom)return;
      try{const page=await image(box);if(frame!==generation||id!==detail||!dialog.open||!page.image_url)return;
        const tile=new Image();tile.className="tile";tile.alt="";tile.src=page.image_url;
        Object.assign(tile.style,{left:(a.left-b.left+a.width*box.left)+"px",top:(a.top-b.top+a.height*box.top)+"px",
          width:(a.width*(box.right-box.left))+"px",height:(a.height*(box.bottom-box.top))+"px"});
        stage.querySelector(".tile")?.remove();stage.append(tile);
      }catch{/* Keep the verified base page, never substitute content from another page. */}
    },180);
  }
  function bump(direction){if(base){const b=stage.getBoundingClientRect();zoom(direction===0?1:scale*(direction>0?1.5:1/1.5),b.left+b.width/2,b.top+b.height/2)}
    else {font=direction===0?19:clamp(font+direction*3,12,48);stage.style.fontSize=font+"px";}}
  function reset(){generation++;detail++;clearTimeout(timer);fingers.clear();gesture=null;textPinch=null;base=null;measure=null;scale=1;x=0;y=0;stage.replaceChildren();stage.scrollTop=0;}
  function show(node,w,h,isText,warning=""){
    reset();const {index,total,title}=info();$("full-title").textContent=[title,warning].filter(Boolean).join(" · ");$("full-page").textContent=(index+1)+" / "+total;
    $("full-prev").disabled=index===0;$("full-next").disabled=index+1===total;
    stage.className=isText?"text":"";stage.style.fontSize=font+"px";
    if(w&&h){base=node;measure={w,h};}stage.append(node);if(base)requestAnimationFrame(fit);
  }
  for(const [id,d] of [["full-prev",-1],["full-next",1]]) {
    const button=$(id);let held=null,last=null;
    button.addEventListener("touchstart",e=>{const p=e.touches[0];held=e.touches.length===1?{id:p.identifier,x:p.clientX,y:p.clientY,t:e.timeStamp,page:info().index}:null},{passive:true});
    button.addEventListener("touchmove",e=>{const p=e.touches[0];if(!held||e.touches.length!==1||Math.hypot(p.clientX-held.x,p.clientY-held.y)>9)held=null},{passive:true});
    button.addEventListener("touchcancel",()=>{held=null});
    button.addEventListener("touchend",e=>{const p=e.changedTouches[0],s=held;held=null;
      if(!s||e.touches.length||p.identifier!==s.id||s.page!==info().index||e.timeStamp-s.t>520||button.disabled)return;
      if(e.cancelable)e.preventDefault();last={x:p.clientX,y:p.clientY,t:performance.now()};move(d);
    },{passive:false});
    button.onclick=e=>{if(e.detail&&last&&performance.now()-last.t<650&&Math.hypot(e.clientX-last.x,e.clientY-last.y)<10)return;move(d)};
  }
  stage.onpointerdown=e=>{if(!base||e.button!==0)return;fingers.set(e.pointerId,e);stage.setPointerCapture(e.pointerId);gestureBase()};
  stage.onpointermove=e=>{if(!base||!fingers.has(e.pointerId)||!gesture)return;fingers.set(e.pointerId,e);
    const p=pair([...fingers.values()]),a=gesture.at;zoom(gesture.s*p.d/a.d,a.x,a.y,gesture,{x:p.x-a.x,y:p.y-a.y});};
  function end(e){if(!fingers.delete(e.pointerId))return;gestureBase();refine();}
  stage.onpointerup=end;stage.onlostpointercapture=end;stage.onpointercancel=()=>{fingers.clear();gesture=null;refine()};
  stage.addEventListener("touchstart",e=>{if(base||!stage.classList.contains("text")||e.touches.length!==2)return;
    e.preventDefault();const p=pair(e.touches),r=stage.getBoundingClientRect();textPinch={d:p.d,font,ratio:(stage.scrollTop+p.y-r.top)/Math.max(1,stage.scrollHeight)};},{passive:false});
  stage.addEventListener("touchmove",e=>{if(!textPinch||e.touches.length!==2)return;e.preventDefault();
    const p=pair(e.touches);font=clamp(textPinch.font*p.d/textPinch.d,12,48);stage.style.fontSize=font+"px";
    stage.scrollTop=textPinch.ratio*stage.scrollHeight-p.y+stage.getBoundingClientRect().top;},{passive:false});
  stage.addEventListener("touchend",()=>{textPinch=null});stage.addEventListener("touchcancel",()=>{textPinch=null});
  $("smaller").onclick=()=>bump(-1);$("fit").onclick=()=>bump(0);$("larger").onclick=()=>bump(1);
  function close(refresh=true){if(!dialog.open)return;dialog.close();reset();void fullscreen(false);if(refresh)onClose();}
  $("collapse").onclick=close;dialog.addEventListener("cancel",e=>{e.preventDefault();close()});
  new ResizeObserver(()=>{if(dialog.open&&base){detail++;stage.querySelector(".tile")?.remove();fit();refine()}}).observe(stage);
  return {get active(){return dialog.open},enter(){if(!dialog.open){font=19;dialog.showModal();void fullscreen(true)}},show,close};
}
