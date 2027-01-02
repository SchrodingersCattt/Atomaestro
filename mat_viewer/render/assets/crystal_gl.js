// Standalone, dependency-free viewport. Each element owns one GPU context.
(() => {
"use strict";
if (customElements.get("crystal-gl")) return;
const add=(a,b)=>[a[0]+b[0],a[1]+b[1],a[2]+b[2]];
const mul=(a,k)=>[a[0]*k,a[1]*k,a[2]*k];
const sub=(a,b)=>add(a,mul(b,-1));
const dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
const unit=a=>mul(a,1/(Math.hypot(...a)||1));
const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
const vec=v=>[v.x,v.y,v.z], axes=[[1,0,0],[0,1,0],[0,0,1]];
function basis(z,up){
  z=unit(z);
  let x=cross(up,z);
  if(dot(x,x)<1e-10)x=cross(Math.abs(z[0])<.9?axes[0]:axes[1],z);
  x=unit(x);
  return [x,cross(z,x),z];
}
function mesh(tube){
  const out=[],indices=[],n=tube?12:20,m=tube?1:12;
  function vertex(i,j){
    const a=i*2*Math.PI/n,b=(j/m-.5)*Math.PI;
    const r=tube?1:Math.cos(b),x=r*Math.cos(a),y=r*Math.sin(a);
    out.push(x,y,tube?j:Math.sin(b),x,y,tube?0:Math.sin(b));
  }
  for(let j=0;j<=m;j++)for(let i=0;i<n;i++)vertex(i,j);
  for(let j=0;j<m;j++)for(let i=0;i<n;i++){
    const a=j*n+i,b=j*n+(i+1)%n;
    indices.push(a,b,a+n,b,b+n,a+n);
  }
  return {vertices:new Float32Array(out),indices:new Uint16Array(indices)};
}
function shaderProgram(gl){
  const program=gl.createProgram();
  function attach(kind,code){
    const sh=gl.createShader(kind);
    gl.shaderSource(sh,"#version 300 es\nprecision highp float;\n"+code);
    gl.compileShader(sh);
    if(!gl.getShaderParameter(sh,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(sh));
    gl.attachShader(program,sh);gl.deleteShader(sh);
  }
  attach(gl.VERTEX_SHADER,`
    layout(location=0) in vec3 pos;
    layout(location=1) in vec3 normal;
    layout(location=2) in vec3 offset;
    layout(location=3) in mat3 model;
    layout(location=6) in vec3 color;
    layout(location=7) in float alpha;
    uniform mat3 view;
    uniform vec3 center;
    uniform vec2 scale,pan;
    uniform float depth, perspective;
    out vec3 N,C;
    out float A;
    void main(){
      vec3 p=view*(offset+model*pos-center);
      float w=1.0-perspective*p.z*depth;
      gl_Position=vec4(p.xy*scale+pan*w,-p.z*depth,w);
      N=view*transpose(inverse(model))*normal;
      C=color;
      A=alpha;
    }`);
  attach(gl.FRAGMENT_SHADER,`
    in vec3 N,C;
    in float A;
    out vec4 frag;
    void main(){
      vec3 n=normalize(N), l=normalize(vec3(-.45,.6,1.));
      float spec=pow(max(dot(n,normalize(l+vec3(0,0,1))),0.),32.);
      frag=vec4(C*(.52+.56*max(dot(n,l),0.))+.28*spec,A);
    }`);
  gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));
  return program;
}
function upload(gl,values){
  const b=gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER,b);
  gl.bufferData(gl.ARRAY_BUFFER,values,gl.STATIC_DRAW);
  return b;
}
function batch(gl,shape,rows){
  const vao=gl.createVertexArray();
  gl.bindVertexArray(vao);
  function attr(i,stride,offset,step,size=3){
    gl.enableVertexAttribArray(i);
    gl.vertexAttribPointer(i,size,gl.FLOAT,false,stride*4,offset*4);
    gl.vertexAttribDivisor(i,step);
  }
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,shape.index);
  gl.bindBuffer(gl.ARRAY_BUFFER,shape.buffer);
  attr(0,6,0,0);attr(1,6,3,0);
  upload(gl,new Float32Array(rows));
  for(let i=0;i<5;i++)attr(i+2,16,i*3,1);
  attr(7,16,15,1,1);
  gl.bindVertexArray(null);
  return ()=>{
    if(!rows.length)return;
    gl.bindVertexArray(vao);
    gl.drawElementsInstanced(gl.TRIANGLES,shape.count,gl.UNSIGNED_SHORT,0,rows.length/16);
  };
}
// Opaque instances, then the faded ones (occupancy below one) for a second pass.
function layers(gl,shape,rows){
  const split=[[],[]];
  for(let i=0;i<rows.length;i+=16)split[rows[i+15]<.999?1:0].push(...rows.slice(i,i+16));
  return split.map(part=>batch(gl,shape,part));
}
function prepare(gl,shapes,s){
  const colors=s.atoms.map(a=>{
    const hex=a[3];
    if(/^#[0-9a-f]{6}$/i.test(hex))return [1,3,5].map(i=>parseInt(hex.slice(i,i+2),16)/255);
    return [.55,.59,.64];
  });
  const h=i=>/^(H|D)$/i.test(s.atoms[i][4]);
  const cell=[],points=s.atoms.map(a=>a.slice(0,3));
  function line(rows,a,b,r,color){
    const delta=sub(b,a);
    if(dot(delta,delta)<1e-12)return;
    const [x,y]=basis(delta,axes[1]);
    const [red,green,blue,alpha=1]=color;
    rows.push(...a,...mul(x,r),...mul(y,r),...delta,red,green,blue,alpha);
  }
  if(s.cell)for(let i=0;i<3;i++)for(let j=0;j<4;j++){
    const p=add(mul(s.cell[(i+1)%3],j&1),mul(s.cell[(i+2)%3],j>>1));
    const q=add(p,s.cell[i]);
    if(s.box)points.push(p,q);
    line(cell,p,q,s.cell_radius,[.38,.45,.53]);
  }
  const center=axes.map((_,i)=>{
    let lo=Infinity,hi=-Infinity;
    for(const a of points){lo=Math.min(lo,a[i]);hi=Math.max(hi,a[i]);}
    return (lo+hi)/2;
  });
  const radius=points.reduce((r,p)=>Math.max(r,Math.hypot(...sub(p,center))+.55),1);
  const edges=[];
  for(const [a,b] of s.edges||[])line(edges,a,b,s.edge_radius,[.46,.29,.74]);
  const groups=[false,true].map(hydrogen=>{
    const balls=[],ell=[],sticks=[];
    s.atoms.forEach((a,i)=>{
      if(h(i)!==hydrogen)return;
      const r=a[7];
      const sphere=[r,0,0,0,r,0,0,0,r];
      const alpha=a[8]??1;
      balls.push(...a.slice(0,3),...sphere,...colors[i],alpha);
      if(s.ellipsoids)ell.push(...a.slice(0,3),...(a[6]||sphere),...colors[i],alpha);
    });
    for(const b of s.bonds){
      const i=b[6],j=b[7];
      if((h(i)||h(j))!==hydrogen)continue;
      const a=b.slice(0,3),c=b.slice(3,6),mid=mul(add(a,c),.5),alpha=b[8]??1;
      // Per-bond radius in Å from the server (bond groups can rescale it).
      const r=b[9]??s.bond_radius;
      if(!(r>0))continue;
      line(sticks,a,mid,r,[...colors[i],alpha]);
      line(sticks,mid,c,r,[...colors[j],alpha]);
    }
    return {balls:layers(gl,shapes[0],balls),ell:layers(gl,shapes[0],ell),sticks:layers(gl,shapes[1],sticks)};
  });
  const cam=s.camera;
  const initial=basis(sub(vec(cam.eye),vec(cam.center||{x:0,y:0,z:0})),vec(cam.up));
  return {s,groups,h,hull:batch(gl,shapes[1],edges),center,radius,initial,view:initial,pan:[0,0],zoom:1,selected:[],
          hydrogen:s.hydrogen,box:s.box,ell:s.ellipsoids,cell:batch(gl,shapes[1],cell),
          perspective:cam.projection?.type==="perspective"};
}
class CrystalGL extends HTMLElement {
 connectedCallback(){
  if(!this.querySelector("script")?.textContent && document.readyState==="loading"){
    document.addEventListener("DOMContentLoaded",()=>{if(this.isConnected)this.connectedCallback();},{once:true});
    return;
  }
  if(this.shadowRoot){this.resume?.();return;}
  const root=this.attachShadow({mode:"open"});
  root.innerHTML=`<style>
  :host{display:block;min-height:340px;height:560px;color:#213747;background:white;font:14px/1.35 'Segoe UI',sans-serif}
  *{box-sizing:border-box}section{height:100%;display:flex;flex-direction:column}
  header,nav,footer{display:flex;align-items:center;gap:6px;padding:9px 14px;flex-wrap:wrap}
  header{background:#112735;color:#e4f4fa}b{letter-spacing:.3px;margin-right:15px}
  button,a{font:inherit;font-weight:500;border:0;border-radius:6px;color:inherit;background:none;cursor:pointer;padding:6px 11px;text-decoration:none}
  header button:hover,header a:hover{background:#304c5c}header button[aria-pressed=true]{background:#176c66;color:white}
  nav{background:#f4f7f9;border-bottom:1px solid #dae4eb;gap:3px;padding:6px 12px}
  nav button:hover{background:#e3eaf0}nav button[aria-pressed=true]{background:#d3eee8;color:#076c5d}
  main{flex:1;position:relative;min-height:0;overflow:hidden}
  canvas{position:absolute;width:100%;height:100%;inset:0;touch-action:none;cursor:grab;outline-offset:-3px}
  canvas:active{cursor:grabbing}canvas+canvas{pointer-events:none}
  footer{background:#f4f7f9;border-top:1px solid #dae4eb;font-size:12px;color:#4c6373}
  output{position:absolute;bottom:10px;left:15px;background:#ffffffeb;color:#096557;pointer-events:none}
  small{margin-left:auto}header a{margin-left:auto;font-size:13px}
  @media(max-width:640px){button,a{padding:5px 7px}b,small{display:none}header,nav{padding:5px;font-size:12px}}
  </style><section><header><b>Atomaestro</b></header><nav></nav>
  <main><canvas tabindex="0" aria-label="Crystal structure"></canvas><canvas></canvas><output></output></main>
  <footer><span></span><small>Drag to rotate · Shift + drag to pan · Wheel to zoom · Pick two atoms to measure</small></footer></section>`;
  const el=q=>root.querySelector(q), canvas=el("canvas"),overlay=el("canvas+canvas");
  const gl=canvas.getContext("webgl2",{antialias:true,alpha:false});
  if(!gl){
    el("output").textContent="WebGL 2 unavailable. Enable browser graphics acceleration.";
    if(this.hasAttribute("workbench"))el("header").innerHTML+='<a href="?workbench=1">Workbench</a>';
    return;
  }
  const data=JSON.parse(this.querySelector("script").textContent);
  const program=shaderProgram(gl);
  gl.useProgram(program);gl.enable(gl.DEPTH_TEST);gl.clearColor(1,1,1,1);
  const loc=Object.fromEntries(["view","center","scale","depth","pan","perspective"].map(k=>[k,gl.getUniformLocation(program,k)]));
  const shapes=[false,true].map(t=>{const m=mesh(t),index=gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,index);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,m.indices,gl.STATIC_DRAW);
    return {buffer:upload(gl,m.vertices),index,count:m.indices.length};});
  const models=data.scenes.map(s=>prepare(gl,shapes,s));
  let current,raf=0,drag=null,ratio=1,switched=null;
  const ctx=overlay.getContext("2d");
  function project(p){
    const {view,center,scale,pan,depth,perspective}=current;
    const v=sub(p,center),z=dot(view[2],v);
    const k=scale/(1-(perspective?.31:0)*depth*z);
    return [(1+pan[0])*canvas.width/2+k*dot(view[0],v),(1-pan[1])*canvas.height/2-k*dot(view[1],v),z];
  }
  function draw(){
    raf=0;
    const m=current,w=canvas.width,h=canvas.height;
    if(!w||!h||!m)return;
    gl.viewport(0,0,w,h);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    m.scale=.465*Math.min(w,h)*m.zoom/m.radius;
    m.depth=.7/m.radius;
    const [a,b,c]=m.view;
    gl.uniformMatrix3fv(loc.view,false,[a[0],b[0],c[0],a[1],b[1],c[1],a[2],b[2],c[2]]);
    gl.uniform3fv(loc.center,m.center);
    gl.uniform2f(loc.scale,2*m.scale/w,2*m.scale/h);
    gl.uniform2fv(loc.pan,m.pan);
    gl.uniform1f(loc.depth,m.depth);
    gl.uniform1f(loc.perspective,m.perspective?.31:0);
    if(m.box)m.cell();
    if(m.polyhedra)m.hull();
    const shown=m.hydrogen?m.groups:[m.groups[0]];
    const pass=layer=>{
      for(const g of shown){g.sticks[layer]();(m.ell?g.ell:g.balls)[layer]();}
    };
    pass(0);
    // Faded instances blend over the opaque ones without hiding one another;
    // culling keeps one surface per instance so the alpha is the occupancy.
    gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);
    gl.depthMask(false);gl.enable(gl.CULL_FACE);
    pass(1);
    gl.disable(gl.BLEND);gl.disable(gl.CULL_FACE);gl.depthMask(true);
    if(switched!==null){
      const ms=performance.now()-switched;
      el("output").textContent="Scene submitted in "+ms.toFixed(1)+" ms";
      switched=null;
    }
    ctx.clearRect(0,0,w,h);
    ctx.font="bold "+12*ratio+"px Segoe UI";
    (m.s.cell||axes).forEach((axis,i)=>{
      const v=unit(axis),x=50*ratio,y=h-56*ratio;
      const u=dot(a,v)*31*ratio,t=-dot(b,v)*31*ratio;
      ctx.fillStyle=ctx.strokeStyle=["#d64b40","#148966","#3564c8"][i];
      ctx.lineWidth=2*ratio;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+u,y+t);ctx.stroke();
      ctx.fillText("abc"[i],x+1.2*u-3*ratio,y+1.2*t+4*ratio);
    });
    ctx.strokeStyle="#ff9219";ctx.lineWidth=2*ratio;
    for(const i of m.selected){
      const [x,y]=project(m.s.atoms[i]);ctx.beginPath();ctx.arc(x,y,12*ratio,0,Math.PI*2);ctx.stroke();
    }

  }

  function schedule(){if(!raf)raf=requestAnimationFrame(draw);}
  function resize(){
    ratio=Math.min(devicePixelRatio||1,2);
    canvas.width=overlay.width=Math.round(canvas.clientWidth*ratio);
    canvas.height=overlay.height=Math.round(canvas.clientHeight*ratio);
    schedule();
  }
  const buttons=[];
  function button(where,label,action,pressed){
    const b=document.createElement("button");b.textContent=label;
    b.onclick=()=>{drag=null;action();refresh();schedule();};
    el(where).append(b);if(pressed)buttons.push([b,pressed]);
    return b;
  }
  function refresh(){
    const m=current;
    for(const [b,test] of buttons)b.setAttribute("aria-pressed",String(test()));
    poly.hidden=!m.s.edges?.length;cell.hidden=!m.s.cell;ell.hidden=!m.s.ellipsoids;
    el("span").textContent=m.s.name+"   ·   "+m.s.atoms.filter((_,i)=>m.hydrogen||!m.h(i)).length+
       " atoms   ·   "+m.s.bonds.filter(b=>m.hydrogen||!(m.h(b[6])||m.h(b[7]))).length+" bonds";
    const picked=m.selected.map(i=>m.s.atoms[i]);
    el("output").textContent=picked.map(a=>a[5]).join(" — ")+(picked.length===2?"   "+Math.hypot(...sub(...picked)).toFixed(3)+" Å":"");
  }
  for(const m of models)button("header",m.s.name,()=>{switched=performance.now();current.spin=false;current=m;},()=>m===current);
  if(this.hasAttribute("workbench")){
    const download=document.createElement("a");
    download.href="/viewer.html";download.download="Atomaestro.html";download.textContent="Save HTML";
    el("header").append(download);
    const a=document.createElement("a");a.style.marginLeft="0";a.href="?workbench=1";a.textContent="Workbench ↗";a.target="_blank";a.rel="noopener";el("header").append(a);
  }
  function fit(){current.zoom=1;current.pan=[0,0];}
  function reset(){fit();current.view=current.initial;current.selected=[];}
  button("nav","Reset",reset);button("nav","Fit",fit);
  axes.forEach((_,i)=>button("nav","abc"[i],()=>{
    const v=current.s.cell||axes;current.view=basis(v[i],v[i===2?1:2]);fit();
  }));
  const toggle=(label,key)=>button("nav",label,()=>{current[key]=!current[key];current.selected=[];},()=>current[key]);
  const cell=toggle("Cell","box"),ell=toggle("Ellipsoids","ell");
  const poly=toggle("Polyhedra","polyhedra");
  toggle("Hydrogens","hydrogen");toggle("Perspective","perspective");
  button("nav","Spin",()=>{current.spin=!current.spin;if(current.spin)animate();},()=>current.spin);
  let anim=0,last=0;
  function animate(){
    if(anim)cancelAnimationFrame(anim);
    let m=current,count=0,start=performance.now();last=start;
    function step(now){
      if(current!==m||!m.spin){m.spin=false;return;}
      rotate((now-last)*.00055,0);last=now;count++;
      if(now-start>=1000){el("output").textContent=Math.round(count*1000/(now-start))+" fps";count=0;start=now;}
      draw();anim=requestAnimationFrame(step);
    }
    anim=requestAnimationFrame(step);
  }
  function rotate(dx,dy){
    const [x,y,z]=current.view;
    const horizontal=add(mul(z,Math.cos(dx)),mul(x,-Math.sin(dx)));
    const up=add(mul(y,Math.cos(dy)),mul(horizontal,-Math.sin(dy)));
    current.view=basis(add(mul(horizontal,Math.cos(dy)),mul(y,Math.sin(dy))),up);
  }
  canvas.oncontextmenu=e=>e.preventDefault();
  canvas.onpointerdown=e=>{
    current.spin=false;refresh();canvas.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,pan:e.shiftKey||e.button!==0,moved:0};
  };
  canvas.onpointermove=e=>{
    if(!drag||drag.id!==e.pointerId)return;
    const x=e.clientX-drag.x,y=e.clientY-drag.y;
    drag.moved+=Math.hypot(x,y);drag.x=e.clientX;drag.y=e.clientY;
    if(drag.pan){current.pan[0]+=2*x/canvas.clientWidth;current.pan[1]-=2*y/canvas.clientHeight;}
    else rotate(x*.008,y*.008);
    schedule();
  };
  canvas.onpointerup=e=>{
    if(!drag||drag.id!==e.pointerId)return;
    if(drag.moved<4&&!drag.pan){
      const box=canvas.getBoundingClientRect();
      let best=-1,depth=-Infinity;
      current.s.atoms.forEach((a,i)=>{
        if(!current.hydrogen&&current.h(i))return;
        const [x,y,z]=project(a);
        if(Math.hypot(x/ratio-e.clientX+box.left,y/ratio-e.clientY+box.top)<10&&z>depth){best=i;depth=z;}
      });
      if(best<0||current.selected.length>=2)current.selected=[];
      if(best>=0)current.selected.push(best);
      refresh();schedule();
    }
    drag=null;
  };
  canvas.onlostpointercapture=()=>{drag=null;};
  canvas.onwheel=e=>{
    e.preventDefault();
    const z=current.zoom;
    current.zoom=Math.min(50,Math.max(.08,z*Math.exp(-.0014*e.deltaY*(e.deltaMode?16:1))));
    const f=current.zoom/z;
    current.pan=current.pan.map((p,i)=>p*f+(1-f)*(i?1-2*e.offsetY/canvas.clientHeight:2*e.offsetX/canvas.clientWidth-1));
    schedule();
  };
  canvas.ondblclick=()=>{reset();refresh();schedule();};
  current=models.find(m=>m.s.id===data.active)||models[0];
  if(!current){el("output").textContent="Open a structure in the workbench.";return;}
  this.observer=new ResizeObserver(resize);this.observer.observe(canvas);
  // Clear the ids: schedule() only requests a frame while raf is 0, so a
  // stale id would leave a re-attached element blank after its resize.
  this.stop=()=>{current.spin=false;cancelAnimationFrame(anim);cancelAnimationFrame(raf);anim=raf=0;};
  this.resume=()=>{this.observer.observe(canvas);resize();};
  refresh();resize();
 }
 disconnectedCallback(){this.observer?.disconnect();this.stop?.();}
}
customElements.define("crystal-gl",CrystalGL);
})();
