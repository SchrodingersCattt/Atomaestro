/* A real Dash page and a separate API client share jobs, revisions and bindings. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require(process.argv[2]);
const [, , , chrome, base, directory, mode, fixtureDir] = process.argv;

async function main() {
  const browser=await chromium.launch({executablePath:chrome,headless:true,
    args:["--use-gl=angle","--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  const page=await browser.newPage({viewport:{width:1440,height:900},acceptDownloads:true});
  page.setDefaultTimeout(35000);
  const problems=[];
  page.on("pageerror",err=>problems.push(err.stack || err.message));
  const request=page.request;
  const get=async p=>(await request.get(base+p)).json();
  async function waitForScene(scene, predicate) {
    const deadline = Date.now() + 60000;
    let state;
    while (Date.now() < deadline) {
      state = await get("/api/v2/state?scene_id=" + encodeURIComponent(scene));
      if (predicate(state)) return state;
      await new Promise(resolve => setTimeout(resolve, 150));
    }
    throw new Error("Timed out waiting for scientific layers in Scene " + scene);
  }
  const post=async (p,data)=>{
    const r=await request.post(base+p,{data});
    assert.ok(r.ok(),await r.text());return r.json();
  };
  const job=async data=>{
    const initial=await post("/api/v2/science/jobs",data);
    const start=Date.now();
    while(Date.now()-start<40000) {
      const result=await get("/api/v2/science/jobs/"+initial.job_id);
      if(result.status==="ready" || result.status==="published") return result.result;
      if(result.status!=="running" && result.status!=="queued" && result.status!=="staged") throw new Error(JSON.stringify(result));
      await new Promise(resolve=>setTimeout(resolve,150));
    }
    throw new Error("scientific job did not finish");
  };
  const cap=page.locator("#science-capability"), result=page.locator("#science-result");
  async function finished(name, before) {
    await page.waitForFunction(([n,old])=>{
      const box=document.querySelector("#science-result");
      return box?.dataset.capability===n && box.dataset.artifact!==old;
    },[name,before],{timeout:90000});
    const id=await result.getAttribute("data-artifact");
    return get("/api/v2/science/artifacts/"+id);
  }
  async function run(name) {
    if ((await cap.inputValue())!==name) await cap.selectOption(name);
    const before=await result.getAttribute("data-artifact");
    await page.locator("#science-run").click();
    return finished(name,before);
  }
  async function parameters(name, options, target) {
    await cap.selectOption(name);
    if(target) await page.locator("#science-target").selectOption(target);
    const detail=page.locator("#science-json-editor");
    if(!(await detail.getAttribute("open")) && !(await detail.evaluate(e=>e.open))) await detail.locator("summary").click();
    await page.waitForFunction(()=>document.querySelector("#science-fields").hidden && document.querySelector("#science-json-editor").open);
    await page.locator("#science-json").fill(JSON.stringify(options));
  }
  async function save(label,name) {
    const download=page.waitForEvent("download",{timeout:150000});
    await page.getByText(label,{exact:true}).click();
    await (await download).saveAs(directory+"/"+name);
  }
  try {
    await page.goto(base,{waitUntil:"domcontentloaded"});
    await page.waitForFunction(()=>window.MatterVisCurrentScene?.() &&
      document.querySelector("#crystal-graph .js-plotly-plot")?._fullLayout?.scene?._scene?.glplot,null,{timeout:90000});
    const listed=await get("/api/v2/scenes");
    const sources={path:"scientific_path_start",cf0:"scientific_cf0_parent"};
    const start=listed.scenes.find(s=>s.structure_name===sources[mode]);
    if(start) {
      await page.locator("#scene-tabs").getByText(start.label,{exact:true}).click();
      await page.waitForFunction(s=>window.MatterVisCurrentScene()===s,start.id);
    }
    const scene=await page.evaluate(()=>window.MatterVisCurrentScene());
    if(mode==="molecule") {
      // Unit-cell scope draws a second copy of the water at image (-1,0,0); hydrogens are hidden.
      const before=await get("/api/v2/state?scene_id="+scene);
      await post("/api/v2/state?scene_id="+scene,{display_mode:"unit_cell",
        display_options:before.display_options.filter(o=>o!=="hydrogens")});
      const findOxygen=()=>page.waitForFunction(()=>{
        const gd=document.querySelector("#crystal-graph .js-plotly-plot");
        const indexed=gd && window.MatterVisScenePicking.index(gd);
        const atoms=(indexed?.primitives || []).filter(p=>p.type==="atom");
        const hit=atoms.length===2 && atoms.find(p=>String(p.target.image_shift)==="-1,0,0");
        return hit ? [hit.p[0],hit.p[1]] : null;
      },null,{timeout:90000}).then(h=>h.jsonValue());
      // Known gap: a first selection opens the dock, which can cover an atom near
      // the right edge before the second press lands. Open the dock first.
      await page.mouse.click(...await findOxygen());
      const opened=Date.now()+30000;
      let first=[];
      while(Date.now()<opened && first[0]?.kind!=="atom") {
        await new Promise(resolve=>setTimeout(resolve,150));
        first=(await get("/api/v2/selection?scene_id="+scene)).selection.targets;
      }
      assert.deepEqual(first.map(t=>t.kind),["atom"]);
      // Wait out the double-click window and the canvas refit.
      let point=await findOxygen(), previous=null;
      while(String(point)!==String(previous)) {
        await new Promise(resolve=>setTimeout(resolve,1000));
        previous=point;
        point=await findOxygen();
      }
      await page.mouse.dblclick(...point);
      const deadline=Date.now()+30000;
      let targets=[];
      while(Date.now()<deadline && targets[0]?.kind!=="molecule") {
        await new Promise(resolve=>setTimeout(resolve,150));
        targets=(await get("/api/v2/selection?scene_id="+scene)).selection.targets;
      }
      assert.deepEqual(targets.map(t=>t.kind),["molecule"]);
    }
    if(mode==="highlight") {
      // The formula unit omits some molecules; the unit cell draws every site.
      await post("/api/v2/state?scene_id="+scene,{display_mode:"unit_cell"});
      const shown=await get("/api/v2/state?scene_id="+scene);
      await page.waitForFunction(revision=>{
        const g=document.querySelector("#crystal-graph .js-plotly-plot");
        return g?.layout?.meta?.mattervis_render?.render_revision===revision;
      },shown.render_revision,{timeout:90000});
    }
    await page.locator("#science-open").click();
    await page.waitForFunction(()=>document.querySelector("#science-capability")?.options.length>0);
    const ctx=await get("/api/v2/science/scenes/"+scene);
    assert.ok(ctx.sites.length);
    const address={scene_id:scene,structure_id:ctx.ref.id,expected_revision:ctx.ref.revision};
    if(mode==="core") {
      const initial=await run("composition");
      assert.equal(initial.inputs[0].fingerprint,ctx.fingerprint);
      await save("Archive ZIP","report.zip");
      // Bind another result to a duplicate Scene. The open page keeps showing its original result.
      const duplicate=await post("/api/v2/scenes",{structure:ctx.ref.id,label:"Independent Scene"});
      const probe=await job({...address,capability:"build_supercell",parameters:{a:2}});
      await post("/api/v2/science/artifacts/"+probe.artifact_id+"/bind",{...address,scene_id:duplicate.id});
      assert.equal((await get("/api/v2/state?scene_id="+duplicate.id)).scientific_artifact,probe.artifact_id);
      assert.equal(await page.evaluate(()=>window.MatterVisCurrentScene()),scene);
      assert.equal(await result.getAttribute("data-artifact"),initial.artifact_id);
      await post("/api/v2/science/artifacts/"+probe.artifact_id+"/bind",address);
      await page.waitForFunction(id=>document.querySelector("#science-result")?.dataset.artifact===id,probe.artifact_id);
      const figs=page.locator("#science-result figure");
      await figs.nth(1).waitFor({timeout:90000});
      assert.equal(await figs.nth(0).getAttribute("data-camera"),await figs.nth(1).getAttribute("data-camera"));
      assert.notEqual(await figs.nth(0).getAttribute("data-fingerprint"),await figs.nth(1).getAttribute("data-fingerprint"));
      assert.equal((await get("/api/v2/science/scenes/"+scene)).ref.revision,1);
      await save("Images + evidence","comparison.zip");
      await page.screenshot({path:directory+"/workbench.png"});
      await page.locator("#science-commit").click();
      await page.waitForFunction(id=>window.MatterVisCurrentScene?.() && window.MatterVisCurrentScene()!==id,scene,{timeout:60000});
      const next=await get("/api/v2/science/scenes/"+await page.evaluate(()=>window.MatterVisCurrentScene()));
      assert.equal(next.ref.revision,2);
      assert.equal(next.site_count,2*ctx.site_count);
      await page.locator("#science-undo").click();
      await page.waitForFunction(()=>document.querySelector("#science-source").textContent.includes("revision 1") &&
        !document.getElementById("science-redo").hidden);
      const restored=await get("/api/v2/science/scenes/"+await page.evaluate(()=>window.MatterVisCurrentScene()));
      assert.equal(restored.fingerprint,ctx.fingerprint);
      await page.locator("#science-redo").click();
      await page.waitForFunction(()=>document.querySelector("#science-source").textContent.includes("revision 2") &&
        !document.getElementById("science-undo").hidden);
      assert.equal((await get("/api/v2/science/scenes/"+next.scene_id)).fingerprint,next.fingerprint);
      assert.ok((await request.delete(base+"/api/v2/scenes/"+scene)).ok());
      assert.ok(!(await get("/api/v2/scenes")).scenes.some(s=>s.id===scene));
      await page.locator("#science-library-open").click();
      const reopen=page.locator("#science-library button[data-artifact='"+initial.artifact_id+"']");
      await reopen.click();
      await page.waitForFunction(id=>document.querySelector("#science-result")?.dataset.artifact===id,initial.artifact_id);
      assert.equal((await page.evaluate(()=>window.MatterVisCurrentScene())),next.scene_id);
    } else if(mode==="contacts") {
      await cap.selectOption("interactions");
      const picker=page.getByLabel("Choose a source site for molecule site ids");
      await picker.selectOption(ctx.sites[0].site_id);
      assert.deepEqual(JSON.parse(await page.locator("#science-parameter-molecule_site_ids").inputValue()),[ctx.sites[0].site_id]);
      const m=await run("interactions");
      assert.ok(m.data.contacts.length);
      const row=page.locator("#science-result button[data-contact]").first();
      const contact=await row.getAttribute("data-contact"); await row.click();
      await page.locator(".science-contact-view figure img").waitFor({timeout:90000});
      await waitForScene(scene, st=>{
        const group=st.vector_overlays.find(x=>x.scientific_artifact);
        return group?.arrows?.length && group.arrows.every(a=>a.metadata.contact_id===contact);
      });
      await page.locator("#science-layer").click();
      await waitForScene(scene, st=>!st.vector_overlays.some(g=>g.scientific_artifact));
      assert.equal(await result.getAttribute("data-artifact"),m.artifact_id);
      await page.locator("#science-layer").click();
      const shown=await waitForScene(scene, st=>st.vector_overlays.some(row=>row.scientific_artifact));
      await page.waitForFunction(revision=>{
        const g=document.querySelector("#crystal-graph .js-plotly-plot");
        return g?.layout?.meta?.mattervis_render?.render_revision===revision;
      },shown.render_revision,{timeout:60000});
      await save("Figure + evidence","contact-figure.zip");
      await save("SVG + evidence","contact-svg.zip");
      await page.screenshot({path:directory+"/contacts.png"});
    } else if(mode==="network") {
      await cap.selectOption("polyhedron_network");
      await page.locator("#science-parameter-central").fill("Na");
      await page.locator("#science-parameter-ligand").fill("Cl");
      await page.locator("#science-parameter-hard_cutoff").fill("5.1");
      const m=await run("polyhedron_network");
      assert.ok(m.data.networks[0].components.some(c=>c.rank===3));
      await page.getByLabel("Contact kind").selectOption("corner");
      await page.locator("#science-result button[data-contact]").first().click();
      await page.getByText("Contact evidence",{exact:true}).waitFor();
      await page.locator(".science-contact-view figure img").waitFor({timeout:90000});
      assert.match(await result.innerText(),/Translation rank 3/);
      await save("Images + evidence","network-detail.zip");
      await save("PDF + evidence","network-pdf.zip");
      await page.screenshot({path:directory+"/network.png"});
    } else if(mode==="surface") {
      await parameters("carve_void",{shape:{kind:"sphere",radius:2.0},center_frac:[.97,.2,.15],target_spec:{H2O_1:1}});
      const voidResult=await run("carve_void");
      assert.equal(voidResult.data.members[0].site_count,5);
      await page.locator("#science-commit").click();
      await page.waitForFunction(()=>document.querySelector("#science-source").textContent.includes("revision 2"),null,{timeout:60000});
      const carved=await page.evaluate(()=>window.MatterVisCurrentScene());
      await parameters("surface_terminations",{miller:[0,0,1],layers:2,vacuum:8,selection:"all",mol_charge_map:{H2O:0,N2:0}});
      const slabs=await run("surface_terminations");
      assert.equal(slabs.structures.length,2);
      await page.locator("#science-reference").selectOption("0");
      await page.locator("#science-output").selectOption("1");
      await page.locator(".science-panels[data-index='1'] img").nth(1).waitFor({timeout:90000});
      const figs=result.locator("figure");
      assert.equal(await figs.nth(0).getAttribute("data-camera"),await figs.nth(1).getAttribute("data-camera"));
      await page.screenshot({path:directory+"/surface.png"});
      await save("Images + evidence","terminations.zip");
      await page.getByText("Validate output",{exact:true}).click();
      const validation=await finished("validate",slabs.artifact_id);
      assert.equal(validation.inputs[0].input_kind,"candidate");
      assert.equal(validation.inputs[0].source_artifact.index,1);
      assert.ok(validation.data.checks.length);
      assert.equal((await get("/api/v2/science/scenes/"+carved)).ref.revision,2);
      await page.locator("#science-history").selectOption(slabs.artifact_id);
      await page.waitForFunction(id=>document.querySelector("#science-result").dataset.artifact===id,slabs.artifact_id);
      await page.locator("#science-output").selectOption("1");
      await page.locator("#science-commit").click();
      await page.waitForFunction(()=>document.querySelector("#science-source").textContent.includes("revision 3"),null,{timeout:60000});
      assert.equal((await get("/api/v2/science/scenes/"+await page.evaluate(()=>window.MatterVisCurrentScene()))).site_count,10);
    } else if(mode==="cf0") {
      const target=listed.scenes.find(s=>s.structure_name==="scientific_cf0_replacement");
      assert.ok(target);
      const other=await get("/api/v2/science/scenes/"+target.id);
      const ids=c=>Object.fromEntries(c.sites.map(s=>[s.label,s.site_id]));
      const p=ids(ctx),t=ids(other);
      const options={inventory:[{site:p.OW1,role:"donor",charge:0},{site:p.OW2,role:"spectator",charge:0}],
        scope:"role",role:"donor",source_site:p.OW1,replacement_site:t.N1,source_formula:"H2O",
        source_charge:0,target_charge:0,placement:{source_anchor:p.OW1,target_anchor:t.N1,samples:4},
        mapping:{[p.HW1]:t.H1,[p.HW2]:t.H2},seed:7};
      await parameters("apply_chemical_edit",options,target.id);
      const cf0=await run("apply_chemical_edit");
      assert.equal(cf0.status,"constructed");
      assert.ok(cf0.files["cf0/provenance.json"]);
      await save("Archive ZIP","frozen.zip");
      await page.getByText("Compare changes",{exact:true}).click();
      const diff=await finished("compare_structures",cf0.artifact_id);
      assert.deepEqual(diff.data.composition_delta,{N:1,H:1,O:-1});
      assert.ok(diff.data.contacts.removed.length);
      assert.equal(diff.inputs[1].input_kind,"candidate");
      await result.locator("figure img").nth(1).waitFor({timeout:90000});
      await page.screenshot({path:directory+"/cf0.png"});
      await parameters("apply_chemical_edit",{...options,role:"absent"},target.id);
      const refused=await run("apply_chemical_edit");
      assert.equal(refused.status,"rejected");
      assert.equal(refused.structures.length,0);
      assert.equal((await get("/api/v2/science/scenes/"+scene)).ref.revision,1);
    } else if(mode==="path") {
      const target=listed.scenes.find(s=>s.structure_name==="scientific_path_end");
      await parameters("interpolate_crystal",{n_images:5,method:"se3_screw"},target.id);
      const m=await run("interpolate_crystal");
      assert.deepEqual(m.data.frames.map(f=>f.lambda),[0,.25,.5,.75,1]);
      assert.ok(m.files[m.data.trajectory]);
      const frames=result.locator(".science-panels");
      await frames.locator("figure img").waitFor({timeout:90000});
      const hasBounds=m.data.frames.every(f=>Array.isArray(f.bounds_A));
      assert.equal(await frames.getAttribute("data-view-mode"),hasBounds?"motion":"cell");
      const first=await frames.locator("figure").getAttribute("data-fingerprint");
      const camera=await frames.locator("figure").getAttribute("data-camera");
      await page.locator("#science-path-frame").focus();
      await page.keyboard.press("End");
      await result.locator(".science-panels[data-index='4'] figure img").waitFor({timeout:90000});
      assert.notEqual(await frames.locator("figure").getAttribute("data-fingerprint"),first);
      assert.equal(await frames.locator("figure").getAttribute("data-camera"),camera);
      assert.match(await result.innerText(),/Image 5 \/ 5 · λ 1/);
      if(hasBounds) {
        await page.locator("#science-path-view").selectOption("cell");
        await result.locator(".science-panels[data-view-mode='cell'] figure img").waitFor({timeout:90000});
        assert.notEqual(await frames.locator("figure").getAttribute("data-camera"),camera);
        await page.locator("#science-path-view").selectOption("motion");
        await result.locator(".science-panels[data-view-mode='motion'] figure img").waitFor({timeout:90000});
      }
      await page.locator("#science-path-play").click();
      await result.locator(".science-panels[data-index='1'] figure img").waitFor({timeout:90000});
      await page.locator("#science-path-play").click();
      await page.waitForFunction(()=>{
        const pane=document.querySelector("#science-result .science-panels"), slider=document.getElementById("science-path-frame");
        return pane?.dataset.index===slider?.value && pane.getAttribute("aria-busy")==="false";
      },null,{timeout:90000});
      await page.screenshot({path:directory+"/path.png"});
      await save("Download path animation","path-animation.zip");
      await save("Archive ZIP","path.zip");
    } else if(mode==="replicas") {
      await parameters("disorder_candidates",{method:"enumerate",count:2});
      const m=await run("disorder_candidates");
      assert.equal(m.data.unique_count,2);
      await page.locator("#science-replica-design summary").click();
      const ids=m.data.members.map(member=>member.evidence.realization_id);
      await page.getByLabel("Cell [0, 0, 0]",{exact:true}).selectOption(ids[0]);
      await page.getByLabel("Cell [1, 0, 0]",{exact:true}).selectOption(ids[1]);
      await page.getByText("Build assigned supercell",{exact:true}).click();
      const assembled=await finished("assemble_replica_supercell",m.artifact_id);
      assert.deepEqual(assembled.parameters.realization_ids,ids);
      assert.equal(assembled.structures.length,1);
      assert.equal((await get("/api/v2/science/scenes/"+scene)).ref.revision,1);
      await page.locator("#science-commit").click();
      await page.waitForFunction(()=>document.querySelector("#science-source").textContent.includes("revision 2") &&
        !document.getElementById("science-undo").hidden);
      await page.locator("#science-undo").click();
      await page.waitForFunction(()=>document.querySelector("#science-source").textContent.includes("revision 1") &&
        !document.getElementById("science-redo").hidden);
      assert.equal((await get("/api/v2/science/scenes/"+scene)).fingerprint,ctx.fingerprint);
    } else if(mode==="bundle") {
      const chain=JSON.parse(fs.readFileSync(fixtureDir+"/scientific_chain_winding.json","utf8"));
      await parameters("build_periodic_chains",chain);
      const m=await run("build_periodic_chains");
      assert.deepEqual(m.inputs,[]);
      assert.equal(m.data.cycle_rank,2);
      const native=result.getByRole("region",{name:"Native construction evidence"});
      await native.locator("img").waitFor();
      assert.match(await native.innerText(),/Cycle rank 2/);
      await native.getByLabel("Inspect chain").selectOption("1");
      assert.ok((await native.locator("li").count())>0);
      await save("Archive ZIP","bundle.zip");
      await page.screenshot({path:directory+"/bundle.png"});
      const members=base+"/api/v2/science/artifacts/"+m.artifact_id+"/members/";
      const nativeCif=await (await request.get(members+m.data.projection_member)).body();
      const sidecar=await (await request.get(members+m.data.sidecar_member)).body();
      await cap.selectOption("inspect_periodic_bundle");
      await page.getByLabel("Structure file",{exact:true}).setInputFiles({name:"structure.cif",mimeType:"text/plain",buffer:nativeCif});
      await page.getByLabel("Matching MolCrysKit JSON",{exact:true}).setInputFiles({name:"structure.json",mimeType:"application/json",buffer:sidecar});
      await page.getByText("Use paired files",{exact:true}).click();
      await page.waitForFunction(()=>document.getElementById("science-parameter-sidecar_base64")?.value ||
        document.getElementById("science-parameter-sidecar_text").value.includes("\n"));
      const loaded=await run("inspect_periodic_bundle");
      assert.deepEqual(loaded.data.winding_cycles,m.data.winding_cycles);
      assert.deepEqual(loaded.data.graph_edges,m.data.graph_edges);
      assert.equal(loaded.files[m.data.sidecar_member].sha256,m.files[m.data.sidecar_member].sha256);
    } else if(mode==="statistical") {
      const config=JSON.parse(fs.readFileSync(fixtureDir+"/scientific_forward_poses.json","utf8"));
      config.poses[0].anchor_fractional=[0,0,0];
      await parameters("construct_statistical_disorder",config);
      const average=await run("construct_statistical_disorder");
      assert.deepEqual(average.inputs,[]);
      assert.equal(average.kind,"StatisticalDisorderModel");
      assert.equal(average.structures.length,0);
      assert.ok(average.files[average.data.sidecar_member]);
      const native=result.getByRole("region",{name:"Native construction evidence"});
      await native.getByRole("img",{name:"Marginal atomic occupancies"}).waitFor();
      const selected={};
      for(const [orbit,alts] of Object.entries(average.data.orbits)) {
        selected[orbit]=alts[1].id;
        await native.getByLabel(orbit,{exact:true}).selectOption(alts[1].id);
      }
      await native.getByRole("button",{name:"Use selected realization"}).click();
      await page.waitForFunction(id=>document.getElementById("science-capability").value==="select_ordered_realization" &&
        document.getElementById("science-parameter-artifact_id").value===id,average.artifact_id);
      const ordered=await run("select_ordered_realization");
      assert.equal(ordered.data.representation,"ordered_realization");
      assert.deepEqual(ordered.data.selected_alternatives,selected);
      assert.equal((await get("/api/v2/science/scenes/"+scene)).ref.revision,1);
    } else if(mode==="molecule") {
      await cap.selectOption("materialize_selection");
      await page.locator("#science-parameter-instances").locator("..")
        .getByRole("button",{name:"Use viewport selection"}).click();
      await page.waitForFunction(()=>document.getElementById("science-parameter-instances").value.includes("site_id"));
      const picked=JSON.parse(await page.locator("#science-parameter-instances").inputValue());
      assert.deepEqual(picked.map(p=>p.site_id).sort(),ctx.sites.map(s=>s.site_id).sort());
      assert.equal(picked.length,3,"hidden hydrogens stay in the molecule");
      for(const row of picked) assert.deepEqual(row.image,[-1,0,0]);
      const made=await run("materialize_selection");
      assert.equal(made.status,"constructed");
      assert.equal(made.structures.length,1);
      assert.equal(made.data.n_sites,3);
    } else if(mode==="highlight") {
      const selectedSites=async expected=>{
        const deadline=Date.now()+30000;
        let found=[];
        while(Date.now()<deadline) {
          // Periodic copies repeat a site ID with another image.
          found=[...new Set((await get("/api/v2/science/scenes/"+scene)).selected.map(s=>s.site_id))].sort();
          if(found.join()===expected.join()) break;
          await new Promise(resolve=>setTimeout(resolve,150));
        }
        assert.deepEqual(found,expected);
      };
      const chemistry=await run("chemistry");
      const ring=chemistry.data.rings[0];
      await page.getByRole("button",{name:"Highlight "+ring.cycle_site_ids.length+" sites"}).first().click();
      await selectedSites([...ring.cycle_site_ids].sort());
      assert.equal(await result.getAttribute("data-artifact"),chemistry.artifact_id);
      await parameters("validate",{intermolecular_clash_scale:2});
      const report=await run("validate");
      const finding=report.data.checks.find(c=>c.status==="failed" && c.site_ids.length);
      assert.ok(finding);
      await page.getByRole("button",{name:"Highlight "+finding.site_ids.length+" sites"}).click();
      await selectedSites([...finding.site_ids].sort());
      await page.screenshot({path:directory+"/highlight.png"});
      assert.equal(await result.getAttribute("data-artifact"),report.artifact_id);
      const after=await get("/api/v2/science/scenes/"+scene);
      assert.equal(after.ref.revision,1);
      assert.equal(after.fingerprint,ctx.fingerprint);
      assert.deepEqual(await get("/api/v2/science/artifacts/"+report.artifact_id),report);
    } else if(mode==="io") {
      await parameters("scientific_io",{format:"xyz",mode:"export",strict:true});
      const rejected=await run("scientific_io");
      assert.equal(rejected.status,"rejected");
      assert.ok(rejected.data.fields.some(s=>s.status==="lost" || s.status==="changed"));
      await result.getByRole("region",{name:"Projection fidelity"}).waitFor();
      assert.match(await result.innerText(),/XYZ · refused/);
      await parameters("scientific_io",{format:"native",mode:"export",strict:true});
      const exact=await run("scientific_io");
      assert.equal(exact.data.outcome,"preserved");
      const content=await (await request.get(base+"/api/v2/science/artifacts/"+exact.artifact_id+"/members/"+exact.data.native_member)).body();
      await page.screenshot({path:directory+"/scientific-io.png"});
      const upload=page.waitForResponse(r=>r.url().endsWith("/api/v2/upload") && r.request().method()==="POST");
      await page.setInputFiles("#scene-cif-upload-input",{name:"restored.native.json",mimeType:"application/json",buffer:content});
      const created=await (await upload).json();
      assert.ok(created.scene_id);
      await page.waitForFunction(id=>window.MatterVisCurrentScene()===id,created.scene_id,{timeout:90000});
      const recovered=await get("/api/v2/science/scenes/"+created.scene_id);
      assert.equal(recovered.fingerprint,ctx.fingerprint);
      assert.deepEqual(recovered.sites,ctx.sites);
    }
    assert.deepEqual(problems,[]);
  } catch (error) {
    await page.screenshot({path:directory+"/failure.png"}).catch(()=>{});
    const state=await page.locator("#science-panel").innerText().catch(()=>"");
    console.error("Workbench:",state.slice(0,4500),"Problems:",problems);
    throw error;
  } finally {await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
