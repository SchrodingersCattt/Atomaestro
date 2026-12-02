/* HTTP client for scientific jobs. The page controller does not own polling. */
(() => {
  "use strict";
  const base = "/api/v2/science/";
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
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
  function release(id) {if (id) return fetchOk(base+"jobs/"+id,"DELETE").catch(()=>{});}
  async function poll(id, keep = () => true) {
    while (keep()) {
      const j=await json(base+"jobs/"+id);
      if (j.status==="ready" || j.status==="published") return j.result;
      if (j.status!=="running" && j.status!=="queued" && j.status!=="staged") throw new Error(j.error || "Job "+j.status);
      await delay(300);
    }
    return null;
  }
  window.AtomaestroScienceJobs = {base, fetchOk, json, release, poll};
})();
