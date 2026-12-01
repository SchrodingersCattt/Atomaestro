/* A real Dash page and a separate API client share jobs, revisions and bindings. */
const assert = require("node:assert/strict");
const {chromium} = require(process.argv[2]);
const [, , , chrome, base, directory, mode] = process.argv;

async function main() {
  const browser=await chromium.launch({executablePath:chrome,headless:true,
    args:["--use-gl=angle","--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  const page=await browser.newPage({viewport:{width:1440,height:900},acceptDownloads:true});
  page.setDefaultTimeout(35000);
  const problems=[];
  page.on("pageerror",err=>problems.push(err.message));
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
      if(result.status==="ready") return result.result;
      if(result.status!=="running") throw new Error(JSON.stringify(result));
      await new Promise(resolve=>setTimeout(resolve,150));
    }
    throw new Error("scientific job did not finish");
  };
  const cap=page.locator("#science-capability"), result=page.locator("#science-result");
  async function run(name) {
    if ((await cap.inputValue())!==name) await cap.selectOption(name);
    await page.locator("#science-run").click();
    await page.waitForFunction(n=>document.querySelector("#science-result")?.dataset.capability===n,name,{timeout:60000});
    const id=await result.getAttribute("data-artifact");
    return get("/api/v2/science/artifacts/"+id);
  }
  async function save(label,name) {
    const download=page.waitForEvent("download",{timeout:60000});
    await page.getByText(label,{exact:true}).click();
    await (await download).saveAs(directory+"/"+name);
  }
  try {
    await page.goto(base,{waitUntil:"domcontentloaded"});
    await page.waitForFunction(()=>window.MatterVisCurrentScene?.() &&
      document.querySelector("#crystal-graph .js-plotly-plot")?._fullLayout?.scene?._scene?.glplot,null,{timeout:90000});
    const scene=await page.evaluate(()=>window.MatterVisCurrentScene());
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
    } else if(mode==="contacts") {
      await cap.selectOption("interactions");
      const picker=page.getByLabel("Choose a source site for molecule site ids");
      await picker.selectOption(ctx.sites[0].site_id);
      assert.deepEqual(JSON.parse(await page.locator("#science-parameter-molecule_site_ids").inputValue()),[ctx.sites[0].site_id]);
      const m=await run("interactions");
      assert.ok(m.data.contacts.length);
      const row=page.locator("#science-result button[data-contact]").first();
      const contact=await row.getAttribute("data-contact"); await row.click();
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
      assert.match(await result.innerText(),/Translation rank 3/);
      await page.screenshot({path:directory+"/network.png"});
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
