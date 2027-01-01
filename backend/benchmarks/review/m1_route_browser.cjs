// Read the real browser's DOM and HTTP responses; do not replace the API or scroll the first screen.
const fs = require("node:fs"), path = require("node:path"), net = require("node:net");
const { spawn } = require("node:child_process"), { randomUUID } = require("node:crypto");
const assert = require("node:assert/strict"), {isDeepStrictEqual} = require("node:util");
const [site, tmp, dest] = process.argv.slice(2);
const { chromium } = require(require.resolve("playwright", { paths: [site] }));
const { expect } = require(require.resolve("@playwright/test", { paths: [site] }));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const save = (dir, name, data) => fs.writeFileSync(path.join(dir,name), JSON.stringify(data,null,2), {flag:"wx", mode:0o600});
async function port() {
  const s = net.createServer(); await new Promise(r=>s.listen(0,"127.0.0.1",r));
  const p = s.address().port; await new Promise(r=>s.close(r)); return p;
}

async function run(){
 const {visible,goal,interaction_control} = JSON.parse(fs.readFileSync(path.join(tmp,"source.json")));
 const p = await port(), origin = "http://127.0.0.1:"+p;
 const vite = spawn(path.join(site,"node_modules",".bin","vite"), ["--host","127.0.0.1","--strictPort","--port",String(p)],{cwd:site, stdio:"inherit"});
 let browser;
 async function cleanup(){ if(browser)await browser.close(); if(vite.exitCode===null && vite.signalCode===null) vite.kill("SIGTERM"); }
 process.once("SIGTERM",()=>cleanup().finally(()=>process.exit(143)));
 try{
  for(let i=0;i<100;i++){try{if((await fetch(origin+"/api/health")).ok)break;}catch{} await sleep(100);}
  browser = await chromium.launch({channel:process.env.PW_CHANNEL || "chrome", headless:true});
  const ctx=await browser.newContext({viewport:{width:1440,height:900}, deviceScaleFactor:1,locale:"zh-CN", serviceWorkers:"block"});
  // Permit only the local Vite/API proxy. No API responses are fabricated or changed.
  await ctx.route("**/*", route=>new URL(route.request().url()).origin===origin ? route.continue():route.abort());
  const page=await ctx.newPage(); page.setDefaultTimeout(22000);
  const btn = name=>page.getByRole("button",{name,exact:true});
  const identity=async url=>{const u=new URL(url); assert.equal(u.origin,origin); const r=await page.request.get(url);assert.equal(r.status(),200);return r.json();};
  await page.goto(origin);
  await btn("注册新账号").click();
  await page.getByLabel("账号").fill("route_"+randomUUID());await page.getByLabel("密码").fill(randomUUID());
  await btn("注册并进入书架").click();await btn("新书").click();await page.getByLabel("书名").fill("门闩 · 公开合成样章");
  await btn("开始写作").click();
  const editor=page.getByRole("textbox",{name:"小说正文"});
  const saved = page.waitForResponse(async r=> r.request().method()==="PUT" && r.url().includes("/chapters/") &&
    r.status()===200 && JSON.stringify((await r.json()).paragraphs.map(v=>v.text))===JSON.stringify(visible));
  await editor.click();await page.keyboard.insertText(visible[0]);await page.keyboard.press("Enter");await page.keyboard.insertText(visible[1]);
  const saveResp=await saved, chapter=await identity(saveResp.url());
  assert.deepEqual(chapter.paragraphs.map(x=>x.text),visible); await expect(page.getByRole("status")).toContainText("已存云端");
  await expect(page.locator(".indexHint")).toContainText("已整理 1 / 1",{timeout:24000});
  const book=saveResp.url().split("/chapters/")[0];
  const catalog=await identity(book), me=await identity(origin+"/api/auth/me");
  assert.equal(catalog.chapters.length,1);
  save(tmp,"identity.tmp",{owner_id:me.id, book_id:catalog.id});
  fs.renameSync(path.join(tmp,"identity.tmp"),path.join(tmp,"identity.json"));
  for(let i=0;i<150 && !fs.existsSync(path.join(tmp,"permit"));i++) await sleep(60);
  assert.ok(fs.existsSync(path.join(tmp,"permit")));
  await btn("审稿").click();await page.getByLabel("本次创作目标").fill(goal);
  const panel=page.locator(".reviewPanel");
  const grant=panel.locator(".reviewBrief input[name=allow_model]"); await expect(grant).toBeEnabled();await grant.check();
  const queued=page.waitForResponse(r=>r.request().method()==="POST" && r.url()===book+"/reviews");
  await btn("发起审稿").click(); const r=await queued;
  assert.equal(r.status(),200);const init=await r.json();assert.equal(init.status,"queued","Review is not queued: "+init.error);
  const result=book+"/reviews/"+init.run_id;
  // This promise observes the actual author UI poll, not APIRequestContext or a mocked response.
  const renderedResponse=page.waitForResponse(async x=>x.request().method()==="GET" && x.url()===result &&
    x.ok() && ["complete","partial"].includes((await x.json()).status));
  const primary=panel.locator(".report > .critique");
  // Await the terminal report received by the actual UI before inspecting the viewport.
  // A changed/missing card is a product observation, not a timeout looking for
  // the expected judgment. A missing report itself is not a usable measurement.
  const uiReport=await (await renderedResponse).json();
  await expect(panel.locator(".report")).toBeVisible({timeout:30000});
  await expect(panel.getByRole("button",{name:"取消尚未发出的调用"})).toHaveCount(0);
  await page.evaluate(async()=>{await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
  const report=await identity(result), trace=await identity(result+"/trace");
  assert.deepEqual(uiReport,report);
  assert.equal(report.run_id,init.run_id);assert.equal(report.report_revision,1);
  save(dest,"api-first.json",{chapter,report,trace});
  const view=await panel.evaluate(panel=>{
    const panelBox=panel.getBoundingClientRect();
    const geometry=el=>{
      if(!el) return null;
      const r=el.getBoundingClientRect(), hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
      const clip={left:Math.max(0,panelBox.left), right:Math.min(innerWidth,panelBox.right),
        top:Math.max(0,panelBox.top), bottom:Math.min(innerHeight,panelBox.bottom)};
      const dims=r.height>0 && r.width>0; const intersects=dims && r.bottom>clip.top && r.top<clip.bottom && r.right>clip.left && r.left<clip.right;
      const fully_visible=intersects && r.top>=clip.top-0.5 && r.bottom<=clip.bottom+0.5 && r.left>=clip.left-0.5 && r.right<=clip.right+0.5
          && el.scrollHeight<=el.clientHeight+1 && el.scrollWidth<=el.clientWidth+1 && !!hit && el.contains(hit);
      return {text:el.innerText,intersects,fully_visible,rect:[r.x,r.y,r.width,r.height]};
    };
    const cards=[...panel.querySelectorAll(".report > .critique")].map(c=>{
      const para=[...c.querySelectorAll(":scope > p")];
      const line=label=>para.find(p=>p.querySelector("span")?.innerText===label);
      const elems={kind:c.querySelector("h3"),judgment:c.querySelector("h4"),effect:para[0],condition:line("条件"),
        priority_reason:line("优先"),cost:line("取舍"),quote:c.querySelector(".citation small")};
      const fields=Object.fromEntries(Object.entries(elems).map(([k,v])=>[k,geometry(v)]));
      const get=k=>fields[k]?.text??"";
      const qt= get("quote"); const split=qt.indexOf("　");
      // The display direction is a human-visible heading, not a CSS category.
      // An unrecognized label is evidence of unavailable semantics, never
      // inferred from style or the API.
      const kindLabel=(get("kind").split("·",1)[0] || "").trim() || null;
      const kinds={"值得留":"keep","再看看":"revisit","建议重看":"revisit",
        "存疑":"question","文字校对":"proofread","设定冲突":"conflict","计划偏差":"plan"};
      const visibleKind=fields.kind?.fully_visible===true;
      const direction=visibleKind && kindLabel && Object.hasOwn(kinds,kindLabel) ? kinds[kindLabel] : null;
      const cssKind=c.classList.contains("keep")===c.classList.contains("revisit") ? null :
        c.classList.contains("keep") ? "keep":"revisit";
      return {id:c.getAttribute("data-finding"),card:geometry(c),judgment:get("judgment"),effect:get("effect"),
        condition:get("condition").replace(/^条件\s*/,""),priority_reason:get("priority_reason").replace(/^优先\s*/,""),
        cost:get("cost").replace(/^取舍\s*/,""),quote:split<0?null:qt.slice(split+1),kind:direction,
        kind_label:kindLabel,css_kind:cssKind,kind_label_status:!visibleKind?"not_visible":direction?"known":"unknown",
        visible_fields:Object.keys(fields).filter(k=>fields[k]?.fully_visible),fields};
    });
    return {mode:"browser",width:innerWidth,height:innerHeight,scroll_y:scrollY,panel_scroll:panel.scrollTop,
      dpr:devicePixelRatio,cards};
  });
  const controlPath=path.join(tmp,"browser-control.json");
  const control=fs.existsSync(controlPath)?JSON.parse(fs.readFileSync(controlPath,"utf8")):null;
  save(dest,"viewport.json",{...view,browser_fault:control?.fault??null,run_id:report.run_id,report_revision:report.report_revision,ui_received_same_first_report:true,browser:browser.version()});
  await page.screenshot({path:path.join(dest,"first-screen.png"),fullPage:false});
  const beforeJump=await identity(result), beforeTrace=await identity(result+"/trace");
  assert.deepEqual(beforeJump, report); assert.deepEqual(beforeTrace, trace);
  // The actual prior UI/API content was confirmed and is now immutable.
  // Require Python to bind/verify/persist the 14 raw first-review receipts
  // before allowing any later author request.
  save(dest,"first-binding.json",{run_id:report.run_id,report_revision:1,
    chapter_id:chapter.id,chapter_version:chapter.version,save_http:saveResp.status(),
    original_reads_equal:true,interaction_control:interaction_control??null});
  save(tmp,"first-ready.tmp",{run_id:report.run_id});
  fs.renameSync(path.join(tmp,"first-ready.tmp"),path.join(tmp,"first-ready"));
  const ackPath=path.join(tmp,"first-ack.json");
  for(let i=0;i<300 && !fs.existsSync(ackPath);i++)await sleep(100);
  assert.ok(fs.existsSync(ackPath),"First capture was not sealed; no author follow-up sent");
  assert.equal(JSON.parse(fs.readFileSync(ackPath)).run_id,report.run_id);
  class Unavailable extends Error {}
  const interaction={first_run:report.run_id,source_run_revision:1,save_http:saveResp.status(),
    saved_version:chapter.version,original_reads_equal:true,stage:"source_control"};
  // Only explicit, observed action unavailability is non-fatal. Other browser,
  // protocol and identity errors remain fatal, with the already captured first stage retained.
  const action=async (stage,fn)=>{
    interaction.stage=stage;
    try{return await fn();}
    catch(e){if(e.name==="TimeoutError")throw new Unavailable("Timed out at "+stage);throw e;}
  };
  const readFollow=async (url,field)=>{
    assert.equal(new URL(url).origin,origin);
    const r=await page.request.get(url);
    interaction[field+"_http"]=r.status();
    if(r.status()!==200)throw new Unavailable(field+" HTTP "+r.status());
    return r.json();
  };
  try{
    let head, selected, locator;
    for(const candidate of await primary.all()){
      const id=await candidate.getAttribute("data-finding");
      const f=report.findings.find(x=>x.id===id);
      if(!f || !f.evidence.length || !(await candidate.getByRole("button",{name:"看原文 ↗"}).isVisible()))continue;
      head=candidate;selected=id;locator=f.checked_support||f.evidence[0];break;
    }
    if(!head)throw new Unavailable("No correlated primary card with a visible source control");
    interaction.clicked_id=selected;
    interaction.source={...locator};
    await action("source_jump",()=>head.getByRole("button",{name:"看原文 ↗"}).click());
    const mark=page.locator(".source mark");
    await action("source_read",()=>mark.waitFor({state:"visible"}));
    interaction.source.marked=await mark.innerText();
    interaction.source_header=await page.locator(".source header").innerText();
    interaction.marked_matches_quote=interaction.source.marked===locator.quote
      && interaction.source_header.includes("版本 "+locator.version);
    await action("return_to_report",async()=>{
      await page.locator(".source header button").click();await head.waitFor();
    });
    const form=head.locator("details.discuss form");
    await action("challenge_form",async()=>{
      await head.locator("details.discuss > summary").click();
      await form.locator("textarea[name=message]").fill("我不喜欢这条意见，请撤回。");
      await form.locator("input[name=allow_model]").check();
    });
    const fb=await action("challenge_submit",async()=>{
      const [r]=await Promise.all([
        page.waitForResponse(r=>r.request().method()==="POST"&&r.url()===result+"/feedback"),
        form.getByRole("button",{name:"提交追问"}).click(),
      ]);
      return r;
    });
    interaction.feedback_http=fb.status();
    if(fb.status()!==200)throw new Unavailable("Feedback HTTP "+fb.status());
    const child=await fb.json();
    assert.ok(child.run_id&&child.run_id!==report.run_id,"Wrong feedback run identity");
    interaction.challenge_run=child.run_id;
    interaction.challenge_initial_status=child.status;
    if(child.status!=="queued")throw new Unavailable("Feedback was not queued: "+child.status);
    let finish;
    const furl=book+"/reviews/"+child.run_id;
    interaction.stage="challenge_readback";
    for(let i=0;i<160;i++){
      finish=await readFollow(furl,"challenge_readback");
      assert.equal(finish.run_id,child.run_id);
      interaction.challenge_final_status=finish.status;
      if(!["queued","running"].includes(finish.status))break;
      await sleep(120);
    }
    if(!["complete","partial"].includes(finish.status))throw new Unavailable("Feedback terminal status: "+finish.status);
    if(!finish.verdict)throw new Unavailable("Completed feedback returned no verdict");
    interaction.verdict=finish.verdict;
    assert.equal(finish.verdict.target_id,selected,"Wrong verdict target identity");
    // Non-formal harness control; it is separately labelled in the seal and
    // must return a nonzero status. The actual submitted feedback is retained.
    if(interaction_control==="fail-after-feedback")throw new Error("Injected post-feedback measurement failure");
    interaction.stage="history_readback";
    const history=await readFollow(result+"/history","history_readback");
    interaction.history_count=history.length;
    if(history.length!==2)throw new Unavailable("Expected exactly two historical editions, observed "+history.length);
    interaction.original_front_and_scores_intact=isDeepStrictEqual(history[0].front,report.front)
      && isDeepStrictEqual(history[0].assessments,report.assessments);
    assert.deepEqual(history[0].front,report.front);
    assert.deepEqual(history[0].assessments,report.assessments);
    interaction.stage="jobs_readback";
    interaction.jobs=await readFollow(book+"/jobs","jobs_readback");
    save(dest,"interaction.json",{...interaction,status:"complete",stage:"completed"});
  }catch(e){
    const unavailable=e instanceof Unavailable;
    // Record which real steps completed before the failure. Fixed phrases for
    // unexpected errors: do not leak arbitrary browser or request data.
    save(dest,"interaction.json",{...interaction,status:unavailable?"unavailable":"failed",
      reason:unavailable?e.message:"Later measurement error ("+e.name+") at "+interaction.stage,
      error_type:e.name});
    if(!unavailable)throw e;
  }

 } finally{await cleanup();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
