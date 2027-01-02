/* Render scientific evidence as accessible controls and records. Source IDs
 * and producer-supplied units stay visible when contact filters change. */
(() => {
  "use strict";
  const {el, button, option, caption} = window.AtomaestroScienceForms;
  function rows(object) { return Object.entries(object || {}); }
  function text(value) {
    if (value == null) return "—";
    if (Array.isArray(value) && value.every(v => v == null || typeof v !== "object")) return value.join(", ");
    if (typeof value === "number") return String(Number(value.toPrecision(7)));
    return String(value);
  }
  function record(key, value) {
    if (!value || typeof value !== "object" || (Array.isArray(value) && value.length < 8 && value.every(v => typeof v !== "object"))) {
      const line = el("div", null, {class:"science-report-record"});
      line.append(el("strong", caption(key) + " · "), document.createTextNode(text(value)));
      return line;
    }
    const details = el("details", null, {class:"science-report-record"});
    const entries = rows(value);
    details.append(el("summary", caption(key) + " (" + entries.length + ")"));
    details.addEventListener("toggle", () => {
      if (!details.open || details.children.length > 1) return;
      const body = el("div");
      let count = 0;
      function next() {
        body.lastElementChild?.matches(".science-more") && body.lastElementChild.remove();
        for (const [k, v] of entries.slice(count, count + 30)) body.append(record(k, v));
        count += 30;
        if (count < entries.length) {
          const more = button("Show more", next);
          more.className = "science-more";
          body.append(more);
        }
      }
      next(); details.append(body);
    });
    return details;
  }
  function link(label, href, filename) {
    const a = el("a", label, {href, class:"science-link"});
    if (filename) a.download = filename;
    return a;
  }
  function assemblyControls(m,api) {
    const section=el("details",null,{id:"science-replica-design"});
    section.append(el("summary","Assign realizations to supercell positions"));
    const dimensions=el("div",null,{class:"science-row"}), cells=el("div");
    const generate=button("Build assigned supercell",()=>{
      const scaling=[...dimensions.querySelectorAll("input")].map(i=>Number(i.value));
      const ids=[...cells.querySelectorAll("select")].map(s=>s.value);
      if(ids.length && ids.every(Boolean)) api.assemble({scaling,realization_ids:ids,ensemble_artifact_id:m.artifact_id});
    });
    function grid() {
      cells.replaceChildren();generate.disabled=true;
      const [a,b,c]=[...dimensions.querySelectorAll("input")].map(i=>Number(i.value));
      if(![a,b,c].every(x=>Number.isInteger(x)&&x>=1)) return;
      if(a*b*c>128) {cells.textContent="Use Parameter JSON for designs with more than 128 cells.";return;}
      for(let i=0;i<a;i++) for(let j=0;j<b;j++) for(let k=0;k<c;k++) {
        const name="Cell ["+[i,j,k].join(", ")+"]", label=el("label",name);
        const select=el("select",null,{"aria-label":name});
        select.append(option("","Choose a realization…"));
        for(const member of m.data.members) {
          const id=member.evidence.realization_id;
          if(![...select.options].some(o=>o.value===id)) select.append(option(id,member.label+" · "+id.slice(0,10)));
        }
        select.onchange=()=>{generate.disabled=![...cells.querySelectorAll("select")].every(s=>s.value);};
        label.append(select);cells.append(label);
      }
    }
    for(const [i,axis] of ["a","b","c"].entries()) {
      const label=el("label",axis), input=el("input",null,{type:"number",min:1,step:1,
        value:i===0?2:1,"aria-label":"Scaling "+axis});
      input.onchange=grid;label.append(input);dimensions.append(label);
    }
    section.append(dimensions,cells,generate);grid();return section;
  }
  function filterContacts(box, manifest, api) {
    const data = manifest.data;
    const networks = data.networks || [];
    const contacts = data.contacts || [];
    let which = 0, filter = "", selected = null, visible = true;
    const controls = el("div", null, {class:"science-actions"});
    const table = el("div", null, {"aria-label":"Scientific contacts"});
    const evidence = el("div"), dimensions = el("div"), preview = el("div",null,{class:"science-panels science-contact-view"});
    let chooseNetwork, chooseKind;
    const overlay = button("Hide layer", () => {
      visible = !visible;
      overlay.textContent = visible ? "Hide layer" : "Show layer";
      overlay.setAttribute("aria-pressed", String(visible));
      preview.hidden = !visible;
      api.bind({visible, contact_id:selected, network_index:networks.length ? which : null, kinds:filter ? [filter] : null});
    });
    overlay.id = "science-layer"; overlay.setAttribute("aria-pressed","true");
    controls.append(overlay);
    if (networks.length) {
      chooseNetwork = el("select", null, {"aria-label":"Conditional network"});
      networks.forEach((_, i) => chooseNetwork.append(option(i, "Network " + (i+1))));
      chooseNetwork.onchange = () => { which=Number(chooseNetwork.value); filter=""; changed(); };
      controls.append(chooseNetwork);
    }
    chooseKind = el("select", null, {"aria-label":"Contact kind"});
    chooseKind.onchange = () => { filter = chooseKind.value; changed(); };
    controls.append(chooseKind);
    function ofNetwork() { return contacts.filter(c => c.network_index == null || c.network_index === which); }
    function changed() {
      selected = null; visible = true; overlay.textContent = "Hide layer"; overlay.setAttribute("aria-pressed","true");
      evidence.replaceChildren();
      preview.replaceChildren(); preview.hidden=false;
      api.clearContact();
      render();
      api.bind({visible:true, network_index:networks.length ? which : null, kinds:filter ? [filter] : null});
    }
    function render() {
      const available = ofNetwork();
      chooseKind.replaceChildren(option("", "All contact kinds"));
      const kinds = [...new Set(available.map(c => c.subtype || c.kind))];
      kinds.forEach(k => chooseKind.append(option(k, caption(k))));
      chooseKind.value = filter;
      const network = networks[which];
      dimensions.replaceChildren();
      if (network) {
        const ranks = (network.components || []).map(c => c.rank);
        dimensions.append(el("p", "Translation rank " + (ranks.join(", ") || "—") + " · " +
          (data.configuration_status || "") + " · " + (data.centre_disorder || "")));
        if (network.boundary) dimensions.append(record("Boundary classification", network.boundary));
      }
      const list = filter ? available.filter(c => c.subtype === filter || c.kind === filter) : available;
      table.replaceChildren(el("h3", list.length + " contacts"));
      let count = 0;
      function next() {
        table.querySelector(".science-more")?.remove();
        for (const item of list.slice(count, count+24)) {
          const row = el("div", null, {class:"science-row"});
          const btn = button(caption(item.subtype || item.kind), () => {
            selected = item.id;
            visible = true;
            overlay.textContent = "Hide layer"; overlay.setAttribute("aria-pressed","true");
            table.querySelectorAll("button[data-contact]").forEach(b => b.setAttribute("aria-pressed", String(b === btn)));
            evidence.replaceChildren(el("h3", "Contact evidence"));
            for (const [k, v] of rows(item)) evidence.append(record(k,v));
            api.bind({visible:true, contact_id:selected, network_index:networks.length ? which : null});
            preview.hidden=false;
            api.contact(selected,preview);
          });
          btn.dataset.contact = item.id; btn.setAttribute("aria-pressed", String(item.id===selected));
          const metric = rows(item.metrics).find(([k,v]) => k.toLowerCase().includes("distance") && typeof v==="number");
          const sites = Object.values(item.participants || {}).map(p => (p.site_ids || []).join(", ")).join(" → ");
          const image = item.right_image_shift || item.image;
          row.append(btn, el("span", [metric && text(metric[1])+" Å", sites, image && "image ["+image.join(", ")+"]"].filter(Boolean).join(" · ")));
          table.append(row);
        }
        count += 24;
        if (count < list.length) {const more=button("Show more contacts", next); more.className="science-more"; table.append(more);}
      }
      next();
    }
    render(); box.append(controls, dimensions, preview, table, evidence);
  }

  function renderResult(box, m, api) {
    const url = "/api/v2/science/artifacts/" + encodeURIComponent(m.artifact_id);
    const title = api.title(m.capability);
    box.replaceChildren(el("h3", title + " · " + m.status));
    box.dataset.artifact = m.artifact_id;
    box.dataset.capability = m.capability;
    const refs=m.inputs.map(s=>s.ref.id+" @"+s.ref.revision).join(" → ");
    box.append(el("p", (refs?refs+" · ":"")+"MolCrysKit " + m.molcryskit_version, {class:"science-meta"}));
    if (m.warnings?.length) box.append(record("Warnings",m.warnings));
    const actions = el("div",null,{class:"science-actions"});
    actions.append(link("Archive ZIP", url+"/export", title + ".zip"),
                   link("Report JSON", url, m.capability + ".json"));
    if (api.canCapture(m)) actions.append(button("Figure + evidence", () => api.capture()));
    box.append(actions);
    const contactReport = Array.isArray(m.data.contacts) && Array.isArray(m.data.segments);
    if (contactReport) filterContacts(box, m, api);
    // Highlighting only selects drawn atoms; the report itself is not edited.
    function highlightable(node, siteIds) {
      if (!siteIds?.length || !api.canHighlight(m)) return node;
      const row=el("div");
      row.append(node, button("Highlight "+siteIds.length+" sites", () => api.highlight(siteIds)));
      return row;
    }
    if (m.data.rings?.length) {
      const rings=el("div",null,{"aria-label":"Rings"});
      m.data.rings.forEach((item,i) => rings.append(highlightable(
        record("Ring " + (i+1) + " · " + item.symbols.join("-"), item), item.cycle_site_ids)));
      box.append(rings);
    }
    if (m.data.checks) {
      const checks=el("div",null,{"aria-label":"Validation checks"});
      for (const item of m.data.checks) {
        checks.append(highlightable(record(item.name + " · " + item.status, item), item.site_ids));
      }
      box.append(checks);
    }
    const fidelity=m.capability==="scientific_io" && Array.isArray(m.data.fields);
    if (fidelity) {
      const audit=el("section",null,{"aria-label":"Projection fidelity"});
      audit.append(el("h3",String(m.data.format).toUpperCase()+" · "+m.data.outcome));
      if(m.data.reason) audit.append(el("p",m.data.reason));
      for(const row of m.data.fields) {
        const line=el("div",null,{class:"science-report-record"});
        line.append(el("strong",caption(row.field)+" · "+row.status),el("div",row.detail,{class:"science-meta"}));
        audit.append(line);
      }
      box.append(audit);
    }
    const frames=m.data.frames || [];
    if (m.kind==="Path" && m.status==="constructed" && frames.length) {
      const pane=el("div",null,{class:"science-panels"}), value=el("output");
      const slider=el("input",null,{id:"science-path-frame",type:"range",min:0,max:frames.length-1,value:0,
        "aria-label":"Path image"});
      const notes=el("div"), play=button("Play path",()=>togglePlay());
      play.id="science-path-play";
      const framing=el("select",null,{id:"science-path-view","aria-label":"Path framing"});
      if(frames.every(f=>Array.isArray(f.bounds_A))) framing.append(option("motion","Molecular motion"));
      framing.append(option("cell","Unit cell"));
      let timer, playing=false;
      function label() {
        const i=Number(slider.value), row=frames[i];
        value.textContent="Image "+(i+1)+" / "+frames.length+" · λ "+row.lambda;
        notes.replaceChildren();
        if (row.warnings?.length) notes.append(record("Frame warnings",row.warnings));
      }
      function scrub() {
        playing=false; play.textContent="Play path"; label();
        clearTimeout(timer);
        timer=setTimeout(()=>api.view(Number(slider.value),"source",pane,framing.value),120);
      }
      async function togglePlay() {
        playing=!playing;
        play.textContent=playing?"Pause path":"Play path";
        if(!playing) return;
        clearTimeout(timer);
        while(playing && pane.isConnected && !document.getElementById("science-panel").hidden) {
          slider.value=(Number(slider.value)+1)%frames.length; label();
          await api.view(Number(slider.value),"source",pane,framing.value);
          await new Promise(resolve=>setTimeout(resolve,200));
        }
      }
      slider.oninput=framing.onchange=scrub;
      box.append(framing,value,slider,play,notes,pane,button("Download path animation",()=>api.movie(framing.value))); scrub();
    } else if (m.structures.length || (m.inputs.length===2 && m.status==="reported")) {
      const pane=el("div",null,{class:"science-panels"}), controls=el("div",null,{class:"science-actions"});
      const left=el("select",null,{id:"science-reference","aria-label":"Comparison reference"});
      if(m.inputs.length) left.append(option("source","Source · "+m.inputs[0].ref.id));
      const right=el("select",null,{id:"science-output","aria-label":"Scientific output"});
      m.structures.forEach((row,i)=>{left.append(option(i,row.label));right.append(option(i,row.label));});
      if (!m.structures.length) right.append(option(0,m.inputs[1].ref.id+" · revision "+m.inputs[1].ref.revision));
      const policy=el("textarea",null,{rows:2,"aria-label":"Property policies",placeholder:"{}"});
      const policyDetails=el("details"); policyDetails.append(el("summary","Property policies"),policy);
      const select=()=> {api.outputChanged(); return api.view(Number(right.value),!m.inputs.length || left.value==="source"?"source":Number(left.value),pane);};
      left.onchange=right.onchange=select;
      if(m.inputs.length) controls.append(left);
      controls.append(right);
      box.append(controls,pane);
      if (m.structures.length && m.status==="constructed" && api.canStage(m)) {
        box.append(policyDetails);
        const ops=el("div",null,{class:"science-actions"});
        if (api.has("validate")) ops.append(button("Validate output",()=>api.examine("validate",Number(right.value),policy.value)));
        if (api.has("compare_structures")) ops.append(button("Compare changes",()=>api.examine("compare_structures",Number(right.value),policy.value)));
        const commit=button("Commit selected output",()=>api.commit(Number(right.value),policy.value));
        commit.id="science-commit"; ops.append(commit); box.append(ops);
      }
      select();
    }
    if(m.capability==="disorder_candidates" && m.data.members?.length && api.canCapture(m) && api.has("assemble_replica_supercell")) {
      box.append(assemblyControls(m,api));
    }
    for (const [key,value] of rows(m.data)) {
      if (!["segments","checks","frames","rings"].includes(key) && (key!=="contacts" || !contactReport) &&
          (!fidelity || !["fields","reason","outcome","format"].includes(key))) box.append(record(key,value));
    }
    if (rows(m.files).length) {
      const docs=el("details"); docs.append(el("summary","Companion files"));
      for (const [name,desc] of rows(m.files)) {
        const row=el("div",null,{class:"science-row"});
        row.append(link(name,url+"/members/"+name.split("/").map(encodeURIComponent).join("/"),name.split("/").pop()),el("small",desc.bytes+" bytes"));
        docs.append(row);
      }
      box.append(docs);
    }
    box.append(record("Parameters",m.requested_parameters || m.parameters));
    if (m.effective_parameters) box.append(record("Effective parameters",m.effective_parameters));
    if (m.operand?.artifact_id) box.append(record("Input artifact",m.operand.artifact_id));
    box.append(record("Source evidence",m.inputs));
    window.AtomaestroConstruction?.result(m,box,url,api.view);
  }
  window.AtomaestroScienceResults = {renderResult, link};
})();
