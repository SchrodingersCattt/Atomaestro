/* Revision addresses and the local artifact history. The server owns revisions. */
(() => {
  "use strict";
  const histories = new Map();
  function historyFor(id) {if (!histories.has(id)) histories.set(id,[]); return histories.get(id);}
  function remember(id, record) {
    const list=historyFor(id), pos=list.indexOf(record.artifact_id);
    if (pos>=0) list.splice(pos,1);
    list.unshift(record.artifact_id); if (list.length>25) list.pop();
  }
  function address(ctx, target=false) {
    const ref=ctx.ref;
    return target ? {target_scene_id:ctx.scene_id,target_structure_id:ref.id,target_revision:ref.revision,target_frame_ref:ref.frame_ref}
      : {scene_id:ctx.scene_id,structure_id:ref.id,expected_revision:ref.revision,frame_ref:ref.frame_ref};
  }
  window.AtomaestroScienceRevision = {histories, historyFor, remember, address};
})();
