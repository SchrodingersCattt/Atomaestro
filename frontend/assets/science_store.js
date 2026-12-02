/* In-flight scientific jobs for the open page. The server remains the source of truth. */
(() => {
  "use strict";
  window.AtomaestroScienceStore = {
    jobs: new Map(),
    pendingSubmissions: new Set(),
  };
})();
