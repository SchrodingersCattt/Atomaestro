"""Local ORTEP motion must use real projected tensors and follow scene changes."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_orbit_rotates_ellipsoids_and_keeps_motion_until_new_image():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the interaction regression")
    asset = Path(__file__).resolve().parents[2] / "frontend/assets/ortep_orbit.js"
    script = r"""
const assert = require("node:assert/strict");
const frames = [];
const ctx = new Proxy({
    ellipse(...args){ frames.push(args); },
}, {get(target,key){ return target[key] || (()=>{}); }});
const canvas = {style:{},dataset:{},setAttribute(){},getContext(){return ctx;},
                remove(){this.isConnected=false;}};
global.window = {};
global.document = {createElement(){return canvas;}};
require(process.argv[1]);
const orbit = window.MatterVisOrtepOrbit;
const meta = {mattervis_render:{scene_id:'A'},ortep_orbit:{
    sites:[[0,0,0,9,0,0,4,0,1,'red',false,'']],links:[],width:1
}};
const gd = {layout:{meta,images:[{source:"first"}]},clientWidth:500,clientHeight:500,
            appendChild(c){c.isConnected=true;},querySelector(){return null;}};
const front={eye:{x:0,y:0,z:1},up:{x:0,y:1,z:0}};
const side={eye:{x:1,y:0,z:0},up:{x:0,y:1,z:0}};
orbit.begin(gd,front,false);
orbit.paint(gd,side);
assert.equal(frames.length,2);
assert.ok(Math.abs(frames[0][2]/frames[0][3]-1.5)<1e-8);
assert.ok(Math.abs(frames[1][2]/frames[1][3]-2)<1e-8);
orbit.finish(gd,side);
orbit.reconcile(gd,false);
assert.ok(canvas.isConnected);
gd.layout.images[0].source="second";
orbit.reconcile(gd,false);
assert.ok(!canvas.isConnected);
orbit.begin(gd,front,false);
meta.mattervis_render.scene_id="B";
orbit.reconcile(gd,true);
assert.ok(!canvas.isConnected);

// Wheel zoom carries onto the raster, survives later afterplots, and is
// cleared when another scene reuses the same <image> node.
const raster = {style:{}};
gd.querySelector = () => raster;
orbit.begin(gd,front,true);
orbit.paint(gd,{eye:{x:0,y:0,z:0.5},up:{x:0,y:1,z:0}});
orbit.finish(gd,{eye:{x:0,y:0,z:0.5},up:{x:0,y:1,z:0}});
// A wheel-only gesture keeps the view direction: the raster comes back
// at once, zoomed, without waiting for a new image.
assert.ok(!canvas.isConnected);
assert.equal(raster.style.scale,"2");
gd.layout.images[0].source="third";
orbit.reconcile(gd,false);
assert.ok(!canvas.isConnected);
assert.equal(raster.style.scale,"2");
orbit.reconcile(gd,false);
assert.equal(raster.style.scale,"2");
gd.layout.images[0].source="fourth";
orbit.reconcile(gd,false);
assert.equal(raster.style.scale,"2");
// The committed wheel pose is the layout camera: still zoomed.
gd.layout.scene = {camera:{eye:{x:0,y:0,z:0.5},up:{x:0,y:1,z:0}}};
orbit.reconcile(gd,false);
assert.equal(raster.style.scale,"2");
// Reset moves the camera from outside a gesture: the zoom is cleared.
gd.layout.scene = {camera:{eye:{x:0,y:0,z:1},up:{x:0,y:1,z:0}}};
orbit.reconcile(gd,false);
assert.equal(raster.style.scale,"");
meta.mattervis_render.scene_id="C";
orbit.reconcile(gd,false);
assert.equal(raster.style.scale,"");
"""
    subprocess.run([node, "-e", script, str(asset)], check=True)
