/* Page controller for the scientific panel. Job HTTP, revision addresses,
 * and the in-flight job store live in the sibling client modules. Artifact
 * images are produced by the Python projection service. */
(() => {
  "use strict";
  const {byId, el, button, option, makeEditor} = window.AtomaestroScienceForms;
  const {renderResult, link} = window.AtomaestroScienceResults;
  const {base, fetchOk, json, release, poll} = window.AtomaestroScienceJobs;
  const {historyFor, remember, address} = window.AtomaestroScienceRevision;
  const {jobs, pendingSubmissions} = window.AtomaestroScienceStore;
  const api = "/api/v2/";
  let scene = null, context = null, specs = [], active = null, readForm = null;
  let bound = null, sourceGeneration = 0, resultGeneration = 0, viewGeneration = 0;
  let libraryGeneration = 0;
  let viewJob = null, contactId = null, contactJob = null, lastVersion = -1, lastServer = null, staging = null;
  let lastTrigger = null;
  function openNow() {return byId("science-panel") && !byId("science-panel").hidden;}
  function current() {return window.MatterVisCurrentScene?.() || scene;}
  function message(text) {if (byId("science-status")) byId("science-status").textContent = text || "";}
  function friendly(name) {return specs.find(s=>s.name===name)?.title || name;}
  function sameSource(m) {return !["PeriodicBundle","StatisticalDisorderModel"].includes(m.kind) &&
    Boolean(context?.ref && m.inputs[0]?.fingerprint===context.fingerprint);}
  function fail(error) {message(error.message || String(error));}
  function path(id) {return base + "artifacts/" + encodeURIComponent(id);}
  const getContext = (s,q="") => json(base+"scenes/"+encodeURIComponent(s)+"?q="+encodeURIComponent(q));
  function markControls() {
    const job=jobs.get(scene);
    const selected=specs.find(s=>s.name===byId("science-capability").value);
    byId("science-run").disabled=(!context?.ref && !selected?.source_optional) || Boolean(job) || pendingSubmissions.has(scene) || !readForm;
    byId("science-cancel").hidden=!job;
  }
  function clearView() {++viewGeneration; if (viewJob) release(viewJob); viewJob=null;contactJob=null;contactId=null;}
  function discardStage() {
    const old=staging; staging=null;
    if (old && !old.committing) {
      old.promise.then(p=>json(api+"operate/cancel","POST",{candidate_id:p.candidate_id})).catch(()=>{});
    }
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
    byId("science-undo").hidden=byId("science-redo").hidden=true;
    byId("science-source").textContent="Loading scientific source…"; message(""); markControls();
    try {
      const [found, catalog, caps]=await Promise.all([id?getContext(id).catch(error=>({error:error.message})):null,
        json(api+"scenes"),specs.length?null:json(base+"capabilities")]);
      if (seq!==sourceGeneration || !openNow() || scene!==id) return;
      if (caps) specs=caps.capabilities;
      const ctx=found?.ref?found:{scene_id:id,ref:null,fingerprint:null,sites:[],selected:[],matching_sites:0};
      scene=id; context=ctx; bound=ctx.artifact_id;
      byId("science-undo").hidden=!ctx.history?.undo;
      byId("science-redo").hidden=!ctx.history?.redo;
      const title=ctx.ref?ctx.label+" · revision "+ctx.ref.revision+" · "+ctx.site_count+" sites":"No source structure";
      byId("science-source").textContent=title;
      byId("science-source").title=ctx.fingerprint;
      const cap=byId("science-capability"), previous=cap.value;
      cap.replaceChildren();
      for (const [group, pred] of [["Analysis",s=>s.output_kind==="AnalysisReport"],["Operations",s=>s.output_kind!=="AnalysisReport"]]) {
        const g=el("optgroup",null,{label:group});
        for (const spec of specs.filter(pred)) {
          const o=option(spec.name,spec.title + (spec.available?"":" (unavailable)"));
          o.disabled=!spec.available || (!ctx.ref && !spec.source_optional);
          if(!spec.available) o.title=(spec.missing||[]).join(", ");
          g.append(o);
        }
        if(g.children.length) cap.append(g);
      }
      if (specs.some(s=>s.name===previous && s.available && (ctx.ref || s.source_optional))) cap.value=previous;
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
  async function highlight(m,siteIds) {
    const ctx=context;
    const found=await json(base+"scenes/"+encodeURIComponent(ctx.scene_id)+"/targets","POST",
      {site_ids:siteIds,fingerprint:ctx.fingerprint});
    if(current()!==ctx.scene_id || active!==m) return;
    const hidden=found.missing_site_ids.length;
    if(found.targets.length && !window.MatterVisSemantic.select(found.targets,"replace")) {
      throw new Error("Wait for the source structure to finish drawing.");
    }
    message("Highlighted "+found.targets.length+" drawn atoms."+(hidden?" "+hidden+" sites are not drawn.":""));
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
      canCapture:sameSource,
      // Site IDs of a target validation belong to the other structure.
      canHighlight:m=>sameSource(m) && m.data.validated_input!=="target",
      highlight:ids=>highlight(m,ids).catch(fail),
      canStage:m=>Boolean(context?.ref && (!m.inputs.length || sameSource(m))),
      bind:opts=>bind(m,opts).catch(fail), capture:()=>capture(m).catch(fail),
      view:(index,ref,pane,mode)=>view(m,index,ref,pane,null,mode), movie:mode=>movie(m,mode).catch(fail),
      contact:(id,pane)=>view(m,0,"source",pane,id),clearContact:clearView,
      commit:(index,policy)=>commit(m,index,policy).catch(fail),
      examine:(capability,index,policy)=>examine(m,capability,index,policy).catch(fail), outputChanged:discardStage,
      assemble:params=>runRequest(scene,{...address(context),capability:"assemble_replica_supercell",parameters:params}).catch(fail),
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
    if (!sameSource(m) || m.artifact_id!==active?.artifact_id) return;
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
        if (sameSource(result)) await bind(result,{visible:true});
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
    const parameters=readForm();
    const payload={capability:spec.name,parameters};
    if (spec.input_kind==="StatisticalDisorderModel" || spec.input_kind==="PeriodicBundle") {
      const operand={kind:spec.input_kind};
      for (const key of Object.keys(spec.operand_schema.properties)) {
        if (key in parameters) {operand[key]=parameters[key];delete parameters[key];}
      }
      payload.operand=operand;
    } else if (spec.input_kind==="ConstructionRequest" && ctx.ref) {
      payload.fallback_source=address(ctx);
    } else if (ctx.ref) {
      Object.assign(payload,address(ctx));
    }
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
  async function view(m,index,reference,pane,selectedContact=null,mode=null) {
    // A construction can display its native view alongside a source/output comparison.
    const native=mode==="native";
    if (!native) {clearView(); contactId=selectedContact;}
    const tick=viewGeneration, still=()=>active===m && pane.isConnected && (native || tick===viewGeneration) && openNow();
    pane.setAttribute("aria-busy","true");
    if(m.kind==="Path" && pane.querySelector("figure")) {
      pane.querySelector(".science-render-pending")?.remove();
      pane.append(el("small","Rendering image "+(index+1)+"…",{class:"science-render-pending"}));
    } else {
      pane.replaceChildren(el("p",native?"Rendering the archived construction…":selectedContact?"Rendering the selected sites and their periodic images…":"Rendering with a shared camera…"));
    }
    try {
      const request={index,reference,contact_id:selectedContact,view_mode:mode};
      const j=await json(path(m.artifact_id)+"/views","POST",request);
      if (!still()) {release(j.job_id); return;}
      if (!native) viewJob=j.job_id;
      const result=await poll(j.job_id,still);
      if (!still() || !result) {if (native) release(j.job_id); return;}
      pane.replaceChildren();pane.dataset.index=String(index);pane.dataset.viewMode=result.view_mode || "";
      pane.setAttribute("aria-busy","false");
      for (const item of result.panels) {
        const f=el("figure"); f.dataset.camera=JSON.stringify(item.camera); f.dataset.fingerprint=item.png_sha256;
        const caption=el("figcaption",item.label);
        for (const layer of item.options?.symmetry_layers || []) {
          const mark=el("span"," ● "); mark.style.color=layer.color;
          caption.append(mark,document.createTextNode("Operation "+layer.operation_index));
        }
        f.append(el("img",null,{src:item.src,alt:item.label}),caption);pane.append(f);
      }
      if(result.contact) {
        contactJob=j.job_id;
        const caption=el("div",null,{class:"science-contact-identities"});
        for(const row of [...result.contact.endpoints,...result.contact.shared]) {
          const item=el("div");
          item.append(el("strong",row.role+" · "+row.label),el("div","image ["+row.image.join(", ")+"]"),
            el("small",row.site_ids.join(", ")));
          caption.append(item);
        }
        pane.append(caption);pane.dataset.endpointPixels=JSON.stringify(result.contact.endpoint_pixels);
        pane.scrollIntoView({block:"nearest"});
      }
      const exports=el("div",null,{class:"science-actions science-panel-downloads"});
      exports.append(link("Images + evidence",path(m.artifact_id)+"/views/"+j.job_id+"/export","comparison.zip"));
      for(const fmt of ["svg","pdf"]) exports.append(button(fmt.toUpperCase()+" + evidence",()=>vector(m,request,fmt).catch(fail)));
      pane.append(exports);
    } catch (e) {if(still()) {pane.setAttribute("aria-busy","false");pane.replaceChildren(el("p",e.message));}}
  }
  async function vector(m,options,fmt) {
    message("Rendering "+fmt.toUpperCase()+" geometry…");
    const j=await json(path(m.artifact_id)+"/views","POST",{...options,format:fmt});
    const still=()=>active===m && openNow();
    const result=await poll(j.job_id,still);
    if(!still() || !result) {release(j.job_id);return;}
    downloadLink(path(m.artifact_id)+"/views/"+j.job_id+"/export","scientific-vector.zip");message("");
  }
  async function movie(m,viewMode) {
    message("Encoding the path animation…");
    const j=await json(path(m.artifact_id)+"/views","POST",{mode:"gif",view_mode:viewMode});
    const still=()=>active===m && openNow();
    const result=await poll(j.job_id,still);
    if (!still() || !result) {release(j.job_id);return;}
    downloadLink(path(m.artifact_id)+"/views/"+j.job_id+"/export","path-animation.zip");
    message("");
  }
  function downloadLink(url,name) {
    const a=el("a",null,{href:url,download:name});document.body.append(a);a.click();a.remove();
  }
  async function library(append=false,before=null) {
    const box=byId("science-library"), toggle=byId("science-library-open");
    const ticket=++libraryGeneration;
    if (!append && !box.hidden) {
      box.hidden=true;toggle.setAttribute("aria-expanded","false");return;
    }
    box.hidden=false;toggle.setAttribute("aria-expanded","true");
    if (!append) box.replaceChildren(el("p","Loading saved results and jobs…"));
    try {
      const [items,jobList]=await Promise.all([
        json(base+"artifacts?limit=10"+(before?"&before="+encodeURIComponent(before):"")),
        append?null:json(base+"jobs"),
      ]);
      if(ticket!==libraryGeneration || box.hidden) return;
      if(!append) {
        box.replaceChildren();
        const jobsNow=jobList.jobs.filter(j=>j.status==="queued" || j.status==="running" || j.status==="staged" || j.status==="failed");
        if(jobsNow.length) {
          box.append(el("h3","Jobs"));
          for(const job of jobsNow) {
            const row=el("div",null,{class:"science-row"});
            row.append(el("span",(friendly(job.capability)||"Job")+" · "+job.phase));
            if(job.error) row.append(el("small",job.error));
            if(job.status==="queued" || job.status==="running" || job.status==="staged") row.append(button("Cancel",async()=>{
              try {await release(job.job_id); row.replaceChildren(el("span","Cancelled"));} catch(e){fail(e);}
            }));
            box.append(row);
          }
        }
        box.append(el("h3","Saved results"));
      }
      box.querySelector(".science-older")?.remove();
      if(!items.artifacts.length && !append) box.append(el("p","No saved results."));
      for(const item of items.artifacts) {
        const row=el("div",null,{class:"science-row"});
        const a=button(friendly(item.capability)+" · "+item.status,async()=>{
          box.hidden=true;toggle.setAttribute("aria-expanded","false");await showById(item.artifact_id);
        });
        a.dataset.artifact=item.artifact_id;
        const input=(item.inputs||[]).map(i=>i.ref.id+" @"+i.ref.revision).join(" → ");
        a.title=item.artifact_id;
        row.append(a,el("small",input+" · "+item.artifact_id.slice(0,12)),
          link("ZIP",path(item.artifact_id)+"/export",item.capability+".zip"));
        box.append(row);
      }
      if(items.next_cursor) {
        const more=button("Older results",()=>library(true,items.next_cursor));
        more.className="science-older";box.append(more);
      }
    } catch(e) {if(ticket===libraryGeneration) box.replaceChildren(el("p",e.message));}
  }
  function staged(m,index,rawPolicy) {
    const policy=rawPolicy.trim()?JSON.parse(rawPolicy):null;
    const key=m.artifact_id+"/"+index+"/"+JSON.stringify(policy);
    if (staging?.key===key) return staging;
    discardStage();
    const promise=json(path(m.artifact_id)+"/preview","POST",{index,property_policy:policy,destination:address(context)});
    const requestId=crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint32Array(4)),x=>x.toString(16)).join("-");
    staging={key,promise,requestId,committing:false};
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
    const detail=byId("science-result")?.querySelector(".science-contact-view");
    if(contactId && detail && !detail.hidden) {
      if(!contactJob) throw new Error("Wait for the selected contact image to finish drawing.");
      downloadLink(path(m.artifact_id)+"/views/"+contactJob+"/export","contact-figure.zip");
      return;
    }
    const ctx=context, graph=document.querySelector("#crystal-graph .js-plotly-plot");
    if(!ctx || !graph || !window.Plotly) throw new Error("Wait for the source structure to finish drawing.");
    const {mattervis_render:meta, ortep_adp:capturedAdp}=graph.layout?.meta || {};
    if(meta?.scene_id!==ctx.scene_id) throw new Error("The source Scene has not finished drawing.");
    const camera=graph._fullLayout?.scene?._scene?.getCamera?.() || graph._fullLayout?.scene?.camera;
    const png=await window.Plotly.toImage(graph,{format:"png"});
    if(current()!==ctx.scene_id || active!==m) return;
    const blob=await (await fetchOk(path(m.artifact_id)+"/figure","POST",{...address(ctx),camera,
      render_revision:meta.render_revision,scene_generation:meta.scene_generation,
      display_version:meta.display_version,captured_ortep_adp:capturedAdp,png:png.split(",",2)[1]})).blob();
    const url=URL.createObjectURL(blob);
    downloadLink(url,"scientific-figure.zip");setTimeout(()=>URL.revokeObjectURL(url),3000);
  }
  async function moveHistory(direction) {
    const ctx=context, control=byId("science-"+direction);
    if(!ctx?.history?.[direction] || control.disabled) return;
    control.disabled=true;
    try {
      const moved=await json(api+"operate/"+direction,"POST",address(ctx));
      if(current()===ctx.scene_id) {
        window.MatterVisNoteCommitFocus?.({operation:direction,source_scene_id:ctx.scene_id,
          result_scene_id:moved.scene_id,revision:moved.structure.revision});
      }
    } finally {control.disabled=false;}
  }
  function setOpen(value) {
    const panel=byId("science-panel"); if (!panel) return;
    panel.hidden=!value;
    byId("science-open").setAttribute("aria-expanded",String(value));
    if (value) {
      lastTrigger=document.activeElement;
      const id=current();scene=id;loadSource(id);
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
    if(id==="science-library-open") library();
    if(id==="science-undo" || id==="science-redo") moveHistory(id.split("-")[1]).catch(fail);
  });
  document.addEventListener("submit",event=>{
    if(event.target.id==="science-form"){event.preventDefault();submit().catch(fail);}
  });
  document.addEventListener("change",event=>{if(event.target.id==="science-capability") initializeForm();});
  document.addEventListener("keydown",event=>{if(event.key==="Escape" && openNow() && byId("science-panel").contains(event.target)) setOpen(false);});
  window.AtomaestroScience={sync};
})();
