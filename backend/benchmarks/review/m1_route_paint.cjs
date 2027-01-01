// Fixed first-screen instrument only. This is not OCR or a claim about human
// comprehension. A DOM/text range needs both layout and actual paint evidence.
const fs = require("node:fs"), path = require("node:path");
const { createHash } = require("node:crypto");
const METHOD = "text-mask-raster-v1";
const sha = bytes => createHash("sha256").update(bytes).digest("hex");

function collectViewport(panel) {
  const panelBox = panel.getBoundingClientRect();
  const clip = {left:Math.max(0,panelBox.left),right:Math.min(innerWidth,panelBox.right),
    top:Math.max(0,panelBox.top),bottom:Math.min(innerHeight,panelBox.bottom)};
  const inside = r => r.width>0 && r.height>0 && r.left>=clip.left-0.5 && r.top>=clip.top-0.5
    && r.right<=clip.right+0.5 && r.bottom<=clip.bottom+0.5;
  const hit = (el,r) => {
    const h=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
    return !!h && el.contains(h);
  };
  const rect = r=>[r.x,r.y,r.width,r.height];
  const pix=document.createElement("canvas");pix.width=pix.height=1;
  const cx=pix.getContext("2d",{willReadFrequently:true});
  // Canvas resolves CSS computed colors including non-rgb() syntaxes.
  const alpha=color=>{
    if(!color || !CSS.supports("color",color))return null;
    cx.clearRect(0,0,1,1);cx.fillStyle=color;cx.fillRect(0,0,1,1);
    return cx.getImageData(0,0,1,1).data[3]/255;
  };
  const computed=el=>{
    const s=getComputedStyle(el);
    let opacity=1, hidden=false, visibility=true;
    const ancestor=[];
    for(let at=el;at;at=at.parentElement){
      const v=getComputedStyle(at), own=Number(v.opacity);
      opacity*=own;
      if(own!==1 || v.display==="none" || v.visibility!=="visible" || v.contentVisibility==="hidden")
        ancestor.push({tag:at.tagName,opacity:own,display:v.display,visibility:v.visibility,content_visibility:v.contentVisibility});
      hidden ||= v.display==="none" || v.contentVisibility==="hidden";
      visibility &&= v.visibility==="visible";
    }
    const fill=s.webkitTextFillColor==="currentcolor"?s.color:(s.webkitTextFillColor||s.color);
    return {display:s.display,visibility:s.visibility,effective_opacity:opacity,
      ancestors:ancestor,ancestor_display_hidden:hidden,ancestor_visibility_visible:visibility,
      text_fill:fill,text_fill_alpha:alpha(fill),text_shadow:s.textShadow,
      text_stroke_width:s.webkitTextStrokeWidth,text_stroke_color:s.webkitTextStrokeColor,
      font_size:s.fontSize};
  };
  const layout = el => {
    if(!el)return null;
    const r=el.getBoundingClientRect();
    const intersects=r.width>0&&r.height>0&&r.bottom>clip.top&&r.top<clip.bottom&&r.right>clip.left&&r.left<clip.right;
    return {text:el.innerText,dom_text:el.textContent,intersects,
      geometry_visible:inside(r)&&hit(el,r)&&el.scrollHeight<=el.clientHeight+1&&el.scrollWidth<=el.clientWidth+1,
      rect:rect(r)};
  };
  const segmenter=new Intl.Segmenter("zh",{granularity:"grapheme"});
  const geometry=el=>{
    const g=layout(el);
    if(!g)return null;
    const texts=[], styles=[];
    const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
    for(let n=walker.nextNode();n;n=walker.nextNode()){
      if(!n.nodeValue.trim() || n.parentElement.closest("svg,script,style"))continue;
      const style=computed(n.parentElement), styleId=styles.length;
      styles.push(style);
      for(const part of segmenter.segment(n.nodeValue)){
        if(!part.segment.trim())continue;
        const range=document.createRange();
        range.setStart(n,part.index);range.setEnd(n,part.index+part.segment.length);
        const boxes=[...range.getClientRects()];
        texts.push({glyph:part.segment,style:styleId,boxes:boxes.map(rect),
          geometry_visible:boxes.length>0&&boxes.every(r=>inside(r)&&hit(el,r))});
      }
    }
    return {...g,fully_visible:false,paint:{
      status:"pending",reason:null,styles,texts,element:computed(el)
    }};
  };
  const cards=[...panel.querySelectorAll(".report > .critique")].map(c=>{
    const para=[...c.querySelectorAll(":scope > p")];
    const line=label=>para.find(p=>p.querySelector("span")?.innerText===label);
    const elems={kind:c.querySelector("h3"),judgment:c.querySelector("h4"),effect:para[0],
      condition:line("条件"),priority_reason:line("优先"),cost:line("取舍"),quote:c.querySelector(".citation small")};
    const fields=Object.fromEntries(Object.entries(elems).map(([k,v])=>[k,geometry(v)]));
    const get=k=>fields[k]?.text??"";
    const qt=get("quote"), split=qt.indexOf("　");
    const kindLabel=(get("kind").split("·",1)[0]||"").trim()||null;
    const cssKind=c.classList.contains("keep")===c.classList.contains("revisit")?null:c.classList.contains("keep")?"keep":"revisit";
    return {id:c.getAttribute("data-finding"),card:layout(c),judgment:get("judgment"),effect:get("effect"),
      condition:get("condition").replace(/^条件\s*/,""),priority_reason:get("priority_reason").replace(/^优先\s*/,""),
      cost:get("cost").replace(/^取舍\s*/,""),quote:split<0?null:qt.slice(split+1),
      kind:null,kind_label:kindLabel,css_kind:cssKind,kind_label_status:"not_visible",visible_fields:[],fields};
  });
  return {mode:"browser",width:innerWidth,height:innerHeight,scroll_y:scrollY,panel_scroll:panel.scrollTop,
    dpr:devicePixelRatio,cards};
}

function markField(panel,{index,id,field}) {
  const c=panel.querySelectorAll(".report > .critique")[index];
  if(!c || c.getAttribute("data-finding")!==id)throw new Error("Paint sample card identity changed");
  const para=[...c.querySelectorAll(":scope > p")];
  const label={condition:"条件",priority_reason:"优先",cost:"取舍"}[field];
  const el=field==="kind"?c.querySelector("h3"):field==="judgment"?c.querySelector("h4"):
    field==="effect"?para[0]:field==="quote"?c.querySelector(".citation small"):
    para.find(p=>p.querySelector("span")?.innerText===label);
  if(!el || el.hasAttribute("data-m1-paint-mask"))throw new Error("Paint sample field identity changed");
  el.setAttribute("data-m1-paint-mask","active");
}

// All decoding stays in the local browser's Canvas. Each non-whitespace
// grapheme range is sampled; a contribution by only another part of the field
// cannot cover it. This is a conservative witness, not a glyph recognizer.
async function pixelCounts(page,a,b,boxes) {
  return page.evaluate(async ({a,b,boxes})=>{
    async function decode(base64){
      const bytes=Uint8Array.from(atob(base64),x=>x.charCodeAt(0));
      const image=await createImageBitmap(new Blob([bytes],{type:"image/png"}));
      const canvas=document.createElement("canvas");canvas.width=image.width;canvas.height=image.height;
      const ctx=canvas.getContext("2d",{willReadFrequently:true});ctx.drawImage(image,0,0);
      const data=ctx.getImageData(0,0,image.width,image.height).data;
      const result={width:image.width,height:image.height,data};image.close();return result;
    }
    const x=await decode(a),y=await decode(b);
    if(x.width!==y.width||x.height!==y.height||x.width!==innerWidth||x.height!==innerHeight)
      throw new Error("Paint witness requires a stable DPR=1 viewport");
    return boxes.map(list=>{
      let changed=0;
      for(const [left,top,width,height] of list){
        for(let j=Math.max(0,Math.floor(top));j<Math.min(x.height,Math.ceil(top+height));j++)
          for(let i=Math.max(0,Math.floor(left));i<Math.min(x.width,Math.ceil(left+width));i++){
            const k=(j*x.width+i)*4;
            if(x.data[k]!==y.data[k]||x.data[k+1]!==y.data[k+1]||x.data[k+2]!==y.data[k+2]||x.data[k+3]!==y.data[k+3])changed++;
          }
      }
      return changed;
    });
  },{a:a.toString("base64"),b:b.toString("base64"),boxes});
}

const MASK = '[data-m1-paint-mask="active"], [data-m1-paint-mask="active"] * {'+
  '-webkit-text-fill-color: transparent !important; -webkit-text-stroke-color: transparent !important;'+
  'text-shadow: none !important; }';
async function provePaint(page,panel,view,original,dest){
  const folder=path.join(dest,"paint-witness");
  fs.mkdirSync(folder,{mode:0o700});
  // Preserve the original object for the restoration equality check.
  const raw=JSON.stringify(view);
  const samples=[];
  for(let index=0;index<view.cards.length;index++){
    const card=view.cards[index];
    for(const [field,record] of Object.entries(card.fields)){
      if(!record)continue;
      // Take a full-viewport witness, never a locator screenshot that scrolls.
      // It must occur only after the unmodified original screenshot exists.
      const paint=record.paint;
      if(!record.intersects || !paint.texts.some(t=>t.boxes.length))continue;
      const name=path.join("paint-witness",index+"-"+field+".png");
      let image;
      await panel.evaluate(markField,{index,id:card.id,field});
      try{
        image=await page.screenshot({path:path.join(dest,name),fullPage:false,style:MASK,animations:"disabled"});
      }finally{
        await panel.evaluate(root=>{
          const marked=root.querySelectorAll("[data-m1-paint-mask]");
          if(marked.length!==1)throw new Error("Temporary paint mask could not be restored");
          marked[0].removeAttribute("data-m1-paint-mask");
        });
      }
      const boxes=paint.texts.map(t=>t.boxes);
      samples.push({index,field,name,sha256:sha(image),changed:await pixelCounts(page,original,image,boxes)});
    }
  }
  // Confirm the report and its geometry after removing every temporary style.
  await page.evaluate(async()=>{await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
  const restoredView=await panel.evaluate(collectViewport);
  const domStable=JSON.stringify(restoredView)===raw;
  const restoredName="paint-witness/restored.png";
  const restored=await page.screenshot({path:path.join(dest,restoredName),fullPage:false,animations:"disabled"});
  const rasterStable=sha(original)===sha(restored);
  const kinds={"值得留":"keep","再看看":"revisit","建议重看":"revisit","存疑":"question","文字校对":"proofread","设定冲突":"conflict","计划偏差":"plan"};
  for(let index=0;index<view.cards.length;index++){
    const card=view.cards[index];
    for(const [field,record] of Object.entries(card.fields)){
      if(!record)continue;
      const p=record.paint, sample=samples.find(s=>s.index===index&&s.field===field);
      const restoreChanges=sample?await pixelCounts(page,original,restored,p.texts.map(t=>t.boxes)):null;
      p.witness=sample?{path:sample.name,sha256:sample.sha256,changed_pixels_by_grapheme:sample.changed,
        restored_pixel_changes_by_grapheme:restoreChanges}:null;
      const fullyStyled=p.styles.length>0&&p.styles.every(s=>s.display!=="none"&&s.visibility==="visible"
        && !s.ancestor_display_hidden&&s.ancestor_visibility_visible&&Number.isFinite(s.effective_opacity)
        && s.effective_opacity>0&&s.text_fill_alpha!==null&&s.text_fill_alpha>0);
      const knownInvisible=p.styles.length>0&&p.styles.some(s=>s.ancestor_display_hidden
        || !s.ancestor_visibility_visible || s.effective_opacity===0);
      const allGraphemes=p.texts.length>0&&p.texts.every(t=>t.geometry_visible);
      if(!domStable || !rasterStable || (restoreChanges&&restoreChanges.some(n=>n!==0))){
        p.status="unobserved";p.reason="unstable_restoration";
      }else if(!record.geometry_visible||!allGraphemes){
        p.status="unobserved";p.reason="clipped_or_unmeasured_text_range";
      }else if(knownInvisible){
        p.status="not_visible";p.reason="computed_hidden_or_zero_effective_opacity";
      }else if(!fullyStyled){
        p.status="unobserved";p.reason="unproven_text_fill_or_visibility";
      }else if(!sample||sample.changed.length!==p.texts.length||sample.changed.some(n=>n===0)){
        p.status="unobserved";p.reason="text_range_has_no_demonstrated_pixel_contribution";
      }else{
        p.status="observed";p.reason="all_measured_nonspace_grapheme_ranges_contribute_pixels";
        record.fully_visible=true;
      }
    }
    card.visible_fields=Object.keys(card.fields).filter(k=>card.fields[k]?.fully_visible===true);
    const label=card.kind_label;
    card.kind=card.visible_fields.includes("kind")&&label&&Object.hasOwn(kinds,label)?kinds[label]:null;
    card.kind_label_status=!card.visible_fields.includes("kind")?"not_visible":card.kind?"known":"unknown";
  }
  view.paint_witness={method:METHOD,original_path:"first-screen.png",original_sha256:sha(original),
    restored_path:restoredName,restored_sha256:sha(restored),dom_restored:domStable,
    scope:"Fixed first viewport; layout, computed styles, and paired text-mask pixel contributions; not OCR"};
}

module.exports={collectViewport,provePaint,METHOD};
