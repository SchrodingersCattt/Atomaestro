/* The browser holds form and comparison state. Jobs, exact structure refs,
 * staged candidates and immutable evidence remain owned by the Python API. */
(() => {
  "use strict";
  const {byId, el, button, option, makeEditor} = window.AtomaestroScienceForms;
  const {renderResult, link} = window.AtomaestroScienceResults;
  const api = "/api/v2/", base = api + "science/";
  const histories = new Map(), jobs = new Map();
  let scene = null, context = null, specs = [], active = null, readForm = null;
  let bound = null, sourceGeneration = 0, resultGeneration = 0, viewGeneration = 0;
  let viewJob = null, lastVersion = -1, lastServer = null, staging = null;
  const pendingSubmissions = new Set();
  let lastTrigger = null;
  function openNow() {return byId("science-panel") && !byId("science-panel").hidden;}
  function current() {return window.MatterVisCurrentScene?.() || scene;}
  function message(text) {if (byId("science-status")) byId("science-status").textContent = text || "";}
  function friendly(name) {return specs.find(s=>s.name===name)?.title || name;}
  function fail(error) {message(error.message || String(error));}
  function path(id) {return base + "artifacts/" + encodeURIComponent(id);}
  function address(ctx, target=false) {
    const ref=ctx.ref;
    return target ? {target_scene_id:ctx.scene_id,target_structure_id:ref.id,target_revision:ref.revision,target_frame_ref:ref.frame_ref}
      : {scene_id:ctx.scene_id,structure_id:ref.id,expected_revision:ref.revision,frame_ref:ref.frame_ref};
  }
  async function fetchOk(url, method="GET", body) {
    const response = await fetch(url,{method,headers:body===undefined?{}:{"Content-Type":"application/json"},
      body:body===undefined?undefined:JSON.stringify(body),cache:"no-store"});
    if (!response.ok) {
      const payload = await response.json().catch(()=>({}));
      throw new Error(payload.error || payload.message || response.statusText);
    }
    return response;
  }
  const json = async (...args) => (await fetchOk(...args)).json();
  const getContext = (s,q="") => json(base+"scenes/"+encodeURIComponent(s)+"?q="+encodeURIComponent(q));
  const delay = ms => new Promise(resolve=>setTimeout(resolve,ms));
  function release(id) {if (id) return fetchOk(base+"jobs/"+id,"DELETE").catch(()=>{});}
  async function poll(id, keep = () => true) {
    while (keep()) {
      const j=await json(base+"jobs/"+id);
      if (j.status==="ready") return j.result;
      if (j.status!=="running") throw new Error(j.error || "Job "+j.status);
      await delay(300);
    }
    return null;
  }
  function markControls() {
    const job=jobs.get(scene);
    byId("science-run").disabled=!context || Boolean(job) || pendingSubmissions.has(scene) || !readForm;
    byId("science-cancel").hidden=!job;
  }
  function clearView() {++viewGeneration; if (viewJob) release(viewJob); viewJob=null;}
  function discardStage() {
    const old=staging; staging=null;
    if (old && !old.committing) {
      old.promise.then(p=>json(api+"operate/cancel","POST",{candidate_id:p.candidate_id})).catch(()=>{});
    }
  }
  function historyFor(id) {if (!histories.has(id)) histories.set(id,[]); return histories.get(id);}
  function remember(id, record) {
    const list=historyFor(id), pos=list.indexOf(record.artifact_id);
    if (pos>=0) list.splice(pos,1);
    list.unshift(record.artifact_id); if (list.length>25) list.pop();
  }
  function initializeForm() {
    const spec = specs.find(s=>s.name===byId("science-capability").value);
    if (!context || !spec) return;
    byId("science-target-field").hidden=!spec.target_required;
    const id = scene;
    readForm=makeEditor(spec,context,q=>getContext(id,q));
    markControls();
  }
  async function loadSource(id) {
    const seq=++sourceGeneration;
    ++resultGeneration; clearView(); discardStage();
    active=null; context=null; readForm=null; bound=null;
    byId("science-result").replaceChildren(); delete byId("science-result").dataset.artifact;
    byId("science-fields").replaceChildren(); byId("science-target-field").hidden=true;
    byId("science-source").textContent="Loading scientific source…"; message(""); markControls();
    try {
      const [ctx, catalog, caps]=await Promise.all([getContext(id),json(api+"scenes"),specs.length?null:json(base+"capabilities")]);
      if (seq!==sourceGeneration || !openNow() || current()!==id) return;
      if (caps) specs=caps.capabilities;
      scene=id; context=ctx; bound=ctx.artifact_id;
      const title=ctx.label+" · revision "+ctx.ref.revision+" · "+ctx.site_count+" sites";
      byId("science-source").textContent=title;
      byId("science-source").title=ctx.fingerprint;
      const cap=byId("science-capability"), previous=cap.value;
      cap.replaceChildren();
      for (const [group, pred] of [["Analysis",s=>s.output_kind==="AnalysisReport"],["Operations",s=>s.output_kind!=="AnalysisReport"]]) {
        const g=el("optgroup",null,{label:group});
        for (const spec of specs.filter(pred)) {
          const o=option(spec.name,spec.title + (spec.available?"":" (unavailable)"));
          o.disabled=!spec.available; if(!spec.available) o.title=(spec.missing||[]).join(", ");
          g.append(o);
        }
        if(g.children.length) cap.append(g);
      }
      if (specs.some(s=>s.name===previous && s.available)) cap.value=previous;
      const targets=byId("science-target");
      targets.replaceChildren(option("","Choose a second Scene…"));
      for (const item of catalog.scenes) targets.append(option(item.id,item.label || item.structure_name));
      initializeForm();
      const artifact=bound || historyFor(id)[0];
      if (artifact) await showById(artifact);
      else if (jobs.has(id)) message("Computing…");
    } catch (error) {
      if (seq===sourceGeneration) {
        byId("science-source").textContent="Source unavailable";
        fail(error);
      }
    }
  }
  async function showById(id) {
    const sceneAtStart=scene, generation=++resultGeneration;
    try {
      const m=await json(path(id));
      if (sceneAtStart===scene && generation===resultGeneration && openNow()) show(m);
    } catch (e) {if (generation===resultGeneration) fail(e);}
  }
  function show(m) {
    ++resultGeneration; clearView(); discardStage(); active=m; remember(scene,m);
    const box=byId("science-result");
    renderResult(box,m,{
      title:friendly, has:name=>specs.some(s=>s.name===name && s.available),
      canCapture:r=>r.inputs[0].fingerprint===context?.fingerprint,
      bind:opts=>bind(m,opts).catch(fail), capture:()=>capture(m).catch(fail),
      view:(index,ref,pane)=>view(m,index,ref,pane), movie:()=>movie(m).catch(fail),
      commit:(index,policy)=>commit(m,index,policy).catch(fail),
      examine:(capability,index,policy)=>examine(m,capability,index,policy).catch(fail), outputChanged:discardStage,
    });
    const history=historyFor(scene);
    if (history.length>1) {
      const past=el("select",null,{"aria-label":"Previous scientific result",id:"science-history"});
      past.append(option("","Previous results…"));
      for (const id of history.filter(id=>id!==m.artifact_id)) past.append(option(id,id.slice(0,12)));
      past.onchange=()=>past.value && showById(past.value);
      box.append(past);
    }
  }
  async function bind(m, opts) {
    if (!context || m.artifact_id!==active?.artifact_id) return;
    const ctx=context;
    const next=Object.fromEntries(Object.entries(opts).filter(([,v])=>v!=null));
    await json(path(m.artifact_id)+"/bind","POST",{...address(ctx),...next});
    if (scene===ctx.scene_id && active?.artifact_id===m.artifact_id) bound=m.artifact_id;
  }
  async function runRequest(id, payload) {
    if (jobs.has(id)) throw new Error("A scientific job is already running in this Scene.");
    const submitted=await json(base+"jobs","POST",payload);
    jobs.set(id,submitted.job_id);
    if (id===scene) {message("Computing "+friendly(payload.capability)+"…"); markControls();}
    try {
      const result=await poll(submitted.job_id,()=>jobs.get(id)===submitted.job_id);
      if (!result || jobs.get(id)!==submitted.job_id) return;
      remember(id,result);
      if (id===current() && context?.scene_id===id && openNow()) {
        show(result);
        if (context.fingerprint===result.inputs[0].fingerprint) await bind(result,{visible:true});
        message("");
      }
    } finally {
      if (jobs.get(id)===submitted.job_id) jobs.delete(id);
      if (id===scene) markControls();
    }
  }
  async function submit() {
    if (!context || !readForm || pendingSubmissions.has(scene) || jobs.has(scene)) return;
    const ctx=context, spec=specs.find(s=>s.name===byId("science-capability").value);
    const payload={...address(ctx),capability:spec.name,parameters:readForm()};
    pendingSubmissions.add(ctx.scene_id);markControls();
    try {
      if (spec.target_required) {
        const id=byId("science-target").value;
        if (!id) throw new Error("Choose a second Scene.");
        Object.assign(payload,address(await getContext(id),true));
      }
      if(current()!==ctx.scene_id) return;
      await runRequest(ctx.scene_id,payload);
    } finally {pendingSubmissions.delete(ctx.scene_id);markControls();}
  }
  async function cancel() {
    const job=jobs.get(scene); if (!job) return;
    jobs.delete(scene); await release(job); message("Job cancelled.");markControls();
  }
  async function view(m,index,reference,pane) {
    clearView();
    const tick=viewGeneration, still=()=>active===m && tick===viewGeneration && openNow();
    pane.replaceChildren(el("p","Rendering with a shared camera…"));
    try {
      const j=await json(path(m.artifact_id)+"/views","POST",{index,reference});
      if (!still()) {release(j.job_id); return;}
      viewJob=j.job_id;
      const result=await poll(j.job_id,still);
      if (!still() || !result) return;
      pane.replaceChildren();
      for (const item of result.panels) {
        const f=el("figure"); f.dataset.camera=JSON.stringify(item.camera); f.dataset.fingerprint=item.png_sha256;
        f.append(el("img",null,{src:item.src,alt:item.label}),el("figcaption",item.label));pane.append(f);
      }
      pane.append(link("Images + evidence",path(m.artifact_id)+"/views/"+j.job_id+"/export","comparison.zip"));
    } catch (e) {if(still()) pane.replaceChildren(el("p",e.message));}
  }
  async function movie(m) {
    message("Encoding the path animation…");
    const j=await json(path(m.artifact_id)+"/views","POST",{mode:"gif"});
    const still=()=>active===m && openNow();
    const result=await poll(j.job_id,still);
    if (!still() || !result) {release(j.job_id);return;}
    downloadLink(path(m.artifact_id)+"/views/"+j.job_id+"/export","path-animation.zip");
    message("");
  }
  function downloadLink(url,name) {
    const a=el("a",null,{href:url,download:name});document.body.append(a);a.click();a.remove();
  }
  function staged(m,index,rawPolicy) {
    const policy=rawPolicy.trim()?JSON.parse(rawPolicy):null;
    const key=m.artifact_id+"/"+index+"/"+JSON.stringify(policy);
    if (staging?.key===key) return staging;
    discardStage();
    const promise=json(path(m.artifact_id)+"/preview","POST",{index,property_policy:policy});
    staging={key,promise,requestId:crypto.randomUUID(),committing:false};
    const stage=staging;
    promise.catch(()=>{if(staging===stage) staging=null;});
    return stage;
  }
  async function commit(m,index,policy) {
    if (!context || staging?.committing) return;
    const ctx=context, stage=staged(m,index,policy);
    stage.committing=true;
    if (byId("science-commit")) byId("science-commit").disabled=true;
    try {
      const candidate=await stage.promise;
      if (active!==m || current()!==ctx.scene_id) {
        await json(api+"operate/cancel","POST",{candidate_id:candidate.candidate_id});return;
      }
      const result=await json(api+"operate/commit","POST",{...address(ctx),candidate_id:candidate.candidate_id,request_id:stage.requestId});
      if(staging===stage) staging=null;
      if(current()===ctx.scene_id) {
        message("Committed revision "+result.output.revision+".");
        window.MatterVisNoteCommitFocus?.({operation:m.capability,source_scene_id:ctx.scene_id,
          result_scene_id:result.scene_id,revision:result.output.revision});
      }
    } finally {
      stage.committing=false;
      if (byId("science-commit")) byId("science-commit").disabled=false;
    }
  }
  async function examine(m,capability,index,policy) {
    const ctx=context, stage=staged(m,index,policy), candidate=await stage.promise;
    if(active!==m || current()!==ctx.scene_id) return;
    const target=capability==="compare_structures"
      ? {...address(ctx,true),target_candidate_id:candidate.candidate_id}
      : {source_candidate_id:candidate.candidate_id};
    await runRequest(ctx.scene_id,{...address(ctx),capability,parameters:{},...target});
  }
  async function capture(m) {
    const ctx=context, graph=document.querySelector("#crystal-graph .js-plotly-plot");
    if(!ctx || !graph || !window.Plotly) throw new Error("Wait for the source structure to finish drawing.");
    const meta=graph.layout?.meta?.mattervis_render;
    if(meta?.scene_id!==ctx.scene_id) throw new Error("The source Scene has not finished drawing.");
    const camera=graph._fullLayout?.scene?._scene?.getCamera?.() || graph._fullLayout?.scene?.camera;
    const png=await window.Plotly.toImage(graph,{format:"png"});
    if(current()!==ctx.scene_id || active!==m) return;
    const blob=await (await fetchOk(path(m.artifact_id)+"/figure","POST",{...address(ctx),camera,
      render_revision:meta.render_revision,png:png.split(",",2)[1]})).blob();
    const url=URL.createObjectURL(blob);
    downloadLink(url,"scientific-figure.zip");setTimeout(()=>URL.revokeObjectURL(url),3000);
  }
  function setOpen(value) {
    const panel=byId("science-panel"); if (!panel) return;
    panel.hidden=!value;
    byId("science-open").setAttribute("aria-expanded",String(value));
    if (value) {
      lastTrigger=document.activeElement;
      const id=current();if (id) {scene=id;loadSource(id);}
      byId("science-capability").focus();
    } else {
      ++sourceGeneration;++resultGeneration;clearView();discardStage();lastTrigger?.focus();
    }
  }
  function sync(id,state) {
    if (!byId("science-panel") || !id) return;
    if (id!==scene) {
      scene=id;bound=null;lastVersion=-1;byId("science-available").textContent="";
      if(openNow()) loadSource(id);
    }
    if (!state || state.scene_id!==id) return;
    if (state.server_started_at!==lastServer) {lastVersion=-1;lastServer=state.server_started_at;}
    if (Number(state.version)<lastVersion) return;
    lastVersion=Number(state.version);
    const artifact=state.scientific_artifact || null;
    byId("science-available").textContent=artifact?"Result ready":"";
    if (openNow() && context?.scene_id===id && artifact && artifact!==bound) {
      bound=artifact;
      if(active?.artifact_id!==artifact) showById(artifact);
    }
  }
  document.addEventListener("click",event=>{
    const id=event.target.closest("button")?.id;
    if(id==="science-open") setOpen(!openNow());
    if(id==="science-close") setOpen(false);
    if(id==="science-cancel") cancel().catch(fail);
  });
  document.addEventListener("submit",event=>{
    if(event.target.id==="science-form"){event.preventDefault();submit().catch(fail);}
  });
  document.addEventListener("change",event=>{if(event.target.id==="science-capability") initializeForm();});
  document.addEventListener("keydown",event=>{if(event.key==="Escape" && openNow() && byId("science-panel").contains(event.target)) setOpen(false);});
  window.AtomaestroScience={sync};
})();
