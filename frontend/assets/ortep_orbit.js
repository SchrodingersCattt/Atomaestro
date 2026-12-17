/* Flat ORTEP interaction. Reproject the actual Cartesian displacement
 * tensors on the display clock while Plotly owns the orbit and camera. */
(function (root) {
  "use strict";
  const views = new WeakMap();
  const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
  const cross = (a,b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]];
  function unit(a) {
    const length = Math.hypot(...a);
    return length > 1e-10 ? a.map(x => x/length) : null;
  }
  function basis(camera) {
    if (!camera || !camera.eye || !camera.up) return null;
    const c = camera.center || {};
    const v = ["x","y","z"].map(k => camera.eye[k]-(c[k] || 0));
    const z = unit(v);
    const x = z && unit(cross(["x","y","z"].map(k => camera.up[k]),z));
    return x && {x, y:cross(z,x), z, distance:Math.hypot(...v)};
  }
  // Packed upper triangle of probability-scaled Ucart, after the same
  // displacement policy as the vector export. Compute a^T U b.
  function quad(p,a,b) {
    return a[0]*(p[3]*b[0]+p[4]*b[1]+p[5]*b[2]) +
      a[1]*(p[4]*b[0]+p[6]*b[1]+p[7]*b[2]) +
      a[2]*(p[5]*b[0]+p[7]*b[1]+p[8]*b[2]);
  }
  function draw(ctx, model, view, width, height, zoom) {
    const {x,y,z} = view;
    let left=Infinity, right=-Infinity, top=Infinity, bottom=-Infinity, pad=0.5;
    const sites=model.sites.map(p => {
      const u=dot(x,p), v=-dot(y,p);
      const a=quad(p,x,x), b=-quad(p,x,y), d=quad(p,y,y);
      const gap=Math.hypot(a-d,2*b);
      const major=Math.sqrt(Math.max(0,(a+d+gap)/2));
      const minor=Math.sqrt(Math.max(0,(a+d-gap)/2));
      const dx=Math.sqrt(Math.max(0,a)), dy=Math.sqrt(Math.max(0,d));
      left=Math.min(left,u-dx); right=Math.max(right,u+dx);
      top=Math.min(top,v-dy); bottom=Math.max(bottom,v+dy);
      pad=Math.max(pad,major+0.5);
      return {u,v,depth:dot(p,z),major,minor,angle:0.5*Math.atan2(2*b,a-d),p};
    });
    sites.sort((a,b) => a.depth-b.depth);
    const scale=zoom*0.96*Math.min(width/((right-left)*1.1+2*pad),height/((bottom-top)*1.1+2*pad));
    const cx=(width-(left+right)*scale)/2, cy=(height-(top+bottom)*scale)/2;
    ctx.fillStyle="white";
    ctx.fillRect(0,0,width,height);
    ctx.lineCap="round";
    ctx.lineWidth=Math.max(1,model.width*Math.min(width/504,height/432)*zoom);
    for (const l of model.links) {
      const a=cx+scale*dot(l,x), b=cy-scale*dot(l,y);
      const c=cx+scale*(l[3]*x[0]+l[4]*x[1]+l[5]*x[2]);
      const d=cy-scale*(l[3]*y[0]+l[4]*y[1]+l[5]*y[2]);
      for (let k=0;k<2;k++) {
        ctx.strokeStyle=model.sites[l[6+k]][9];
        ctx.beginPath();
        ctx.moveTo(k?c:a,k?d:b);
        ctx.lineTo((a+c)/2,(b+d)/2);
        ctx.stroke();
      }
    }
    ctx.lineWidth=Math.max(1,ctx.lineWidth*1.2/model.width);
    for (const s of sites) {
      const u=cx+s.u*scale, v=cy+s.v*scale, p=s.p;
      ctx.beginPath();
      ctx.ellipse(u,v,s.major*scale,s.minor*scale,s.angle,0,Math.PI*2);
      ctx.fillStyle=ctx.strokeStyle=p[9];
      if (!p[10]) {
        ctx.globalAlpha=0.72; ctx.fill(); ctx.globalAlpha=1;
      } else ctx.setLineDash([3,2]);
      ctx.stroke();
      if (p[10]) ctx.setLineDash([]);
      if (p[11]) ctx.fillText(p[11],u+s.major*scale,v-s.major*scale);
    }
  }
  function begin(gd,camera,wheel) {
    const meta=gd.layout && gd.layout.meta;
    if (!meta || !meta.ortep_orbit) return;
    const start=basis(camera);
    if (!start) return;
    paint(gd,camera);
    const state=views.get(gd);
    if (!state) return;
    state.gesture={start:performance.now(),frames:0,ms:0,wheel,
                   distance:start.distance,zoom:state.zoom,axis:start.z};
  }
  function finish(gd,camera) {
    const state=views.get(gd);
    if (!state || !state.gesture) return;
    const g=state.gesture;
    paint(gd,camera);
    const elapsed=performance.now()-g.start;
    state.gesture=null;
    const view=basis(camera);
    if (view) state.endDistance=view.distance;
    // A wheel-only gesture keeps the view direction, so the server raster
    // is still the right picture at the new zoom. Show it now instead of
    // the hatch-less canvas, which would otherwise wait for a new image.
    if (view && g.wheel && dot(view.z,g.axis)>0.999999) {
      state.canvas.remove();
      scaleRaster(gd,state.zoom);
    }
    if (g.frames>1) console.debug("ORTEP orbit", g.frames, "frames in",
      Math.round(elapsed),"ms, mean draw", (g.ms/g.frames).toFixed(2),"ms");
  }
  function paint(gd,camera) {
    const meta=gd.layout && gd.layout.meta, model=meta && meta.ortep_orbit;
    const view=basis(camera);
    if (!model || !model.sites.length || !view) return;
    const w=gd.clientWidth, h=gd.clientHeight;
    if (!w || !h) return;
    let state=views.get(gd);
    const id=(meta.mattervis_render || {}).scene_id;
    if (!state || state.id!==id) {
      if (state) state.canvas.remove();
      const canvas=document.createElement("canvas");
      canvas.className="mv-ortep-motion";
      canvas.setAttribute("aria-hidden","true");
      canvas.style.cssText="position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:2";
      const ctx=canvas.getContext("2d",{alpha:false});
      if (!ctx) return;
      state={id,canvas,ctx,zoom:1,frames:0};
      views.set(gd,state);
    }
    const {canvas,ctx}=state;
    const ratio=Math.min(root.devicePixelRatio || 1,2);
    if (canvas.width!==Math.round(w*ratio) || canvas.height!==Math.round(h*ratio)) {
      canvas.width=Math.round(w*ratio); canvas.height=Math.round(h*ratio);
    }
    ctx.setTransform(ratio,0,0,ratio,0,0);
    const g=state.gesture;
    const zoom=g && g.wheel
      ? Math.min(12,Math.max(0.1,g.zoom*g.distance/view.distance)) : state.zoom;
    const start=performance.now();
    draw(ctx,model,view,w,h,zoom);
    state.zoom=zoom;
    state.image=gd.layout.images && gd.layout.images[0]?.source;
    if (g) { g.frames++; g.ms+=performance.now()-start; }
    if (!canvas.isConnected) gd.appendChild(canvas);
    canvas.dataset.frames=String(++state.frames);
  }
  // Plotly reuses the same <image> node when the source changes, so the
  // local zoom must be cleared explicitly or it carries over to the next
  // scene or style. Keep it equal to state.zoom while the state lives.
  function scaleRaster(gd, zoom) {
    const raster=gd.querySelector(".imagelayer image");
    if (!raster) return;
    if (zoom===1) { raster.style.scale=""; return; }
    raster.style.transformOrigin="center";
    raster.style.transformBox="fill-box";
    raster.style.scale=String(zoom);
  }
  function reconcile(gd, active) {
    const state=views.get(gd);
    if (!state) return;
    const meta=gd.layout && gd.layout.meta;
    if (!meta || !meta.ortep_orbit || state.id!==(meta.mattervis_render || {}).scene_id) {
      state.canvas.remove();
      views.delete(gd);
      scaleRaster(gd,1);
      return;
    }
    if (active) return;
    // Reset, Fit or a projection change moves the camera from outside a
    // gesture. The raster is then the unzoomed view again.
    const live=basis(gd.layout.scene && gd.layout.scene.camera);
    if (live && state.endDistance && Math.abs(live.distance-state.endDistance)>1e-6*state.endDistance) {
      state.zoom=1;
      state.endDistance=live.distance;
    }
    const image=gd.layout.images && gd.layout.images[0]?.source;
    if (state.canvas.isConnected) {
      // Keep the local picture until the replacement raster arrives.
      if (!image || image===state.image) return;
      state.canvas.remove();
    }
    // Any later afterplot (compass, edits) re-applies the same zoom, so the
    // raster and the next gesture's starting zoom never disagree.
    state.image=image;
    scaleRaster(gd,state.zoom);
  }
  root.MatterVisOrtepOrbit={begin,paint,finish,reconcile};
})(window);
