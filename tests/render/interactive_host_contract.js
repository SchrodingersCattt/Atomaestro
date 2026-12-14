"use strict";

const assert = require("assert").strict;
const fs = require("fs");
const vm = require("vm");

const compassPath = process.argv[2];
const hostPath = process.argv[3];

function node(name) {
  return {
    name,
    attrs: {},
    children: [],
    style: {},
    textContent: "",
    parentNode: null,
    setAttribute(key, value) {
      this.attrs[key] = String(value);
    },
    appendChild(child) {
      this.children.push(child);
      child.parentNode = this;
      return child;
    },
    removeChild(child) {
      this.children = this.children.filter((item) => item !== child);
      child.parentNode = null;
    },
    replaceChildren() {
      this.children.length = 0;
    },
  };
}

function install(ids) {
  const listeners = {mouseup: [], resize: []};
  const observers = [];
  const document = {
    body: node("body"),
    _ids: ids,
    createElementNS(_namespace, name) {
      return node(name);
    },
    getElementById(id) {
      return ids[id] || null;
    },
  };
  const sandbox = {
    console,
    Promise,
    JSON,
    Math,
    Number,
    Object,
    Array,
    Error,
    String,
    Boolean,
    document,
    listeners,
    observers,
    ResizeObserver: class ResizeObserver {
      constructor(fn) {
        this.fn = fn;
        this.disconnected = false;
        observers.push(this);
      }
      observe() {}
      disconnect() {
        this.disconnected = true;
      }
    },
    addEventListener(type, fn) {
      (listeners[type] || (listeners[type] = [])).push(fn);
    },
    removeEventListener(type, fn) {
      listeners[type] = (listeners[type] || []).filter((item) => item !== fn);
    },
    requestAnimationFrame() {
      return 1;
    },
    cancelAnimationFrame() {},
    getComputedStyle() {
      return {position: "relative"};
    },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  document.defaultView = sandbox;
  const calls = [];
  sandbox.Plotly = {
    newPlot(element, data, layout) {
      calls.push({type: "newPlot", id: element.id, data, layout});
      element.data = data;
      element.layout = layout;
      return Promise.resolve();
    },
    react(element, data, layout) {
      calls.push({type: "react", id: element.id, data, layout});
      element.data = data;
      element.layout = layout;
      return Promise.resolve();
    },
    relayout(element, update) {
      calls.push({type: "relayout", id: element.id, update});
      return Promise.resolve();
    },
    restyle(element, update, indices) {
      calls.push({type: "restyle", id: element.id, update, indices});
      return Promise.resolve();
    },
    purge(element) {
      calls.push({type: "purge", id: element.id});
    },
    Plots: {
      resize(element) {
        calls.push({type: "plots.resize", id: element.id});
        return Promise.resolve();
      },
    },
  };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(compassPath, "utf8"), sandbox);
  vm.runInContext(fs.readFileSync(hostPath, "utf8"), sandbox);
  return {sandbox, calls, document};
}

function payload(name, eyeZ) {
  return {
    schema: "mattervis.interactive-export/v1",
    figure: {
      data: [
        {
          type: "mesh3d",
          name,
          hoverinfo: "name",
          meta: {mv_role: "atom", mv_id: "mv:" + name},
          x: [0, 1, 0],
          y: [0, 0, 1],
          z: [0, 0, 0],
          i: [0],
          j: [1],
          k: [2],
        },
        {
          type: "scatter3d",
          name: "unit-cell",
          meta: {mv_role: "unit_cell"},
          x: [0, 1],
          y: [0, 0],
          z: [0, 0],
        },
      ],
      layout: {
        width: 900,
        height: 720,
        paper_bgcolor: "rgba(255,255,255,1)",
        meta: {
          compass: {
            M: [[5, 0, 0], [0, 5, 0], [0, 0, 5]],
            labels: ["a", "b", "c"],
            colors: ["#C7372F", "#22A660", "#2E86C1"],
            anchor: [0.1, 0.18],
          },
          mattervis_style: {
            schema: "mattervis.display-style/v1",
            representation: "ball_stick",
            background: "rgba(255,255,255,1)",
          },
        },
        scene: {
          camera: {
            eye: {x: 0.8, y: 0.45, z: eyeZ},
            center: {x: 0, y: 0, z: 0},
            up: {x: 0, y: 1, z: 0},
            projection: {type: "orthographic"},
          },
          xaxis: {range: [-2, 2], autorange: false},
          yaxis: {range: [-2, 2], autorange: false},
          zaxis: {range: [-2, 2], autorange: false},
        },
      },
    },
    camera: {
      schema: "mattervis.plotly-camera/v1",
      eye: {x: 0.8, y: 0.45, z: eyeZ},
      center: {x: 0, y: 0, z: 0},
      up: {x: 0, y: 1, z: 0},
      projection: "orthographic",
      ranges: {x: [-2, 2], y: [-2, 2], z: [-2, 2]},
    },
    style: {
      schema: "mattervis.display-style/v1",
      representation: "ball_stick",
      background: "rgba(255,255,255,1)",
    },
  };
}

function graph(id, parent) {
  const element = {
    id,
    dataset: {},
    style: {},
    clientWidth: 320,
    clientHeight: 240,
    offsetLeft: 4,
    offsetTop: 6,
    parentElement: parent,
    children: [],
    data: [],
    layout: {},
    _listeners: {},
    _plotly: {},
    ownerDocument: parent.ownerDocument,
    addEventListener(type, fn) {
      this._listeners[type] = fn;
    },
    removeEventListener(type) {
      delete this._listeners[type];
    },
    on(name, fn) {
      this._plotly[name] = fn;
    },
    removeListener(name) {
      delete this._plotly[name];
    },
  };
  element._fullLayout = {
    scene: {
      _scene: {
        getCamera() {
          return element.layout.scene && element.layout.scene.camera;
        },
      },
    },
  };
  parent.ownerDocument._ids[id] = element;
  return element;
}

function compassSvgs(parent) {
  return parent.children.filter(
    (child) => child.attrs && child.attrs["data-mattervis-compass"] === "standalone"
  );
}

function labelsOf(svg) {
  return svg.children
    .filter((child) => child.name === "text")
    .map((child) => child.textContent)
    .sort();
}

async function main() {
  const ids = {};
  const {sandbox, calls} = install(ids);
  const MatterVis = sandbox.MatterVis;
  assert.equal(MatterVis.schemas.export, "mattervis.interactive-export/v1");
  assert.equal(sandbox.__mattervisAttachStandaloneCompass !== undefined, true);

  const parentA = node("div");
  const parentB = node("div");
  parentA.ownerDocument = sandbox.document;
  parentB.ownerDocument = sandbox.document;
  parentA.clientWidth = 320;
  parentA.clientHeight = 240;
  parentB.clientWidth = 300;
  parentB.clientHeight = 200;
  const elementA = graph("view-a", parentA);
  const elementB = graph("view-b", parentB);
  elementB.clientWidth = 300;
  elementB.clientHeight = 200;
  const first = payload("alpha", 1.5);
  const second = payload("beta", 2.5);

  const viewerA = MatterVis.mount(elementA, first);
  const viewerB = MatterVis.mount(elementB, second);
  await viewerA.setCamera(first.camera);
  await viewerB.setCamera(second.camera);

  const plots = calls.filter((call) => call.type === "newPlot");
  assert.equal(plots.length, 2);
  assert.deepEqual(plots.map((call) => call.id).sort(), ["view-a", "view-b"]);
  assert.equal(plots.find((call) => call.id === "view-a").data[0].name, "alpha");
  assert.equal(plots.find((call) => call.id === "view-b").data[0].name, "beta");
  assert.equal(plots[0].layout.width, 320);
  assert.equal(plots[1].layout.width, 300);
  assert.equal(compassSvgs(parentA).length, 1);
  assert.equal(compassSvgs(parentB).length, 1);
  assert.deepEqual(labelsOf(compassSvgs(parentA)[0]), ["a", "b", "c"]);
  assert.equal(elementA.__mvStandaloneCompass.redraws > 0, true);
  assert.equal(elementB.__mvStandaloneCompass.redraws > 0, true);
  assert.equal(sandbox.listeners.mouseup.length, 2);
  const picked = [];
  const unsubscribe = viewerA.onSelect(event => picked.push(event));
  const marker = {
    points: [{data: elementA.data[0], curveNumber: 1, pointNumber: 0,
              customdata: ["atom", 0, "site", "C", 0, "", "mv:atom:0", 9]}]
  };
  elementB._plotly.plotly_click(marker);
  elementA._plotly.plotly_click(marker);
  assert.equal(picked.length, 1);
  assert.equal(picked[0].viewer, "view-a");
  assert.equal(picked[0].sourceIndex, 9);
  assert.equal(picked[0].id, "mv:atom:0");
  assert.equal(picked[0].schema, MatterVis.schemas.selection);
  elementA._plotly.plotly_click({points: [{data: elementA.data[0], pointNumber: 72}]});
  assert.equal(picked[1].sourceIndex, null);
  assert.equal(picked[1].id, "mv:alpha");
  unsubscribe();
  elementA._plotly.plotly_click(marker);
  assert.equal(picked.length, 2);

  elementA.layout.meta.compass.labels = ["x", "y", "z"];
  elementA.__mvStandaloneCompassRedraw();
  assert.deepEqual(labelsOf(compassSvgs(parentA)[0]), ["x", "y", "z"]);
  assert.deepEqual(labelsOf(compassSvgs(parentB)[0]), ["a", "b", "c"]);

  const camera = {
    schema: "mattervis.plotly-camera/v1",
    eye: {x: 1, y: 0, z: 0},
    center: {x: 0, y: 0, z: 0},
    up: {x: 0, y: 0, z: 1},
    projection: "orthographic",
    ranges: {x: [-4, 4], y: [-3, 3], z: [-5, 5]},
    near: 0.01,
  };
  await viewerA.setCamera(camera);
  const cameraCalls = calls.filter(
    (call) => call.type === "relayout"
      && call.update["scene.camera.eye"]
      && call.update["scene.camera.eye"].x === 1
  );
  assert.equal(cameraCalls.length, 1);
  assert.equal(cameraCalls[0].id, "view-a");
  assert.equal(
    JSON.stringify(cameraCalls[0].update["scene.camera.eye"]),
    JSON.stringify(camera.eye)
  );
  assert.equal(JSON.stringify(cameraCalls[0].update["scene.xaxis.range"]), "[-4,4]");
  assert.equal(cameraCalls[0].update.near, undefined);
  assert.equal(elementB.data[0].name, "beta");

  await assert.rejects(
    () => viewerA.setCamera({eye: camera.eye, center: camera.center, up: camera.up}),
    /mattervis\.plotly-camera\/v1/
  );
  await assert.rejects(
    () => viewerA.setStructure(first.figure.data),
    /not a trace list/
  );

  const replacement = payload("gamma", 3);
  await viewerA.setStructure(replacement);
  assert.equal(elementA.data[0].name, "gamma");
  assert.equal(elementB.data[0].name, "beta");
  const reacts = calls.filter((call) => call.type === "react");
  assert.equal(reacts.length, 1);
  assert.equal(reacts[0].id, "view-a");

  await viewerA.setStyle({
    schema: "mattervis.display-style/v1",
    show_cell: false,
    background: "rgba(0,0,0,1)",
  });
  const restyle = calls.filter((call) => call.type === "restyle");
  assert.equal(restyle.length, 1);
  assert.equal(restyle[0].id, "view-a");
  assert.equal(JSON.stringify(restyle[0].indices), "[1]");
  assert.equal(restyle[0].update.visible, false);
  const background = calls.filter(
    (call) => call.type === "relayout" && call.update.paper_bgcolor
  );
  assert.equal(background.length, 1);
  assert.equal(background[0].id, "view-a");
  assert.equal(elementB.layout.paper_bgcolor, "rgba(255,255,255,1)");

  await assert.rejects(
    () => viewerA.setStyle({
      schema: "mattervis.display-style/v1",
      representation: "space_filling",
    }),
    /prepared interactive export payload/
  );
  const styled = payload("delta", 4);
  styled.style.representation = "stick";
  await viewerB.setStyle(styled);
  assert.equal(elementB.data[0].name, "delta");
  assert.equal(elementA.data[0].name, "gamma");

  elementA.clientWidth = 500;
  elementA.clientHeight = 180;
  await viewerA.resize();
  const resized = calls.filter(
    (call) => call.type === "relayout" && call.update.width === 500
  );
  assert.equal(resized.length, 1);
  assert.equal(resized[0].id, "view-a");
  assert.equal(resized[0].update.height, 180);
  assert.equal(
    calls.filter((call) => call.type === "plots.resize" && call.id === "view-b").length,
    0
  );
  const before = calls.filter((call) => call.type === "relayout").length;
  await viewerA.resize();
  assert.equal(calls.filter((call) => call.type === "relayout").length, before);

  await viewerA.dispose();
  assert.equal(elementA._plotly.plotly_click, undefined);
  assert.equal(compassSvgs(parentA).length, 0);
  assert.equal(compassSvgs(parentB).length, 1);
  assert.equal(sandbox.listeners.mouseup.length, 1);
  assert.equal(MatterVis.get("view-a"), null);
  assert.equal(MatterVis.get("view-b"), viewerB);
  assert.equal(calls.some((call) => call.type === "purge" && call.id === "view-a"), true);

  const hiddenParent = node("div");
  hiddenParent.ownerDocument = sandbox.document;
  hiddenParent.clientWidth = 0;
  hiddenParent.clientHeight = 0;
  const hidden = graph("view-hidden", hiddenParent);
  hidden.clientWidth = 0;
  hidden.clientHeight = 0;
  const hiddenViewer = MatterVis.mount(hidden, payload("hidden", 1));
  await hiddenViewer.setCamera(payload("hidden", 1).camera);
  assert.equal(calls.filter((call) => call.id === "view-hidden" && call.type === "newPlot").length, 0);
  hidden.clientWidth = 410;
  hidden.clientHeight = 220;
  const observer = sandbox.observers[sandbox.observers.length - 1];
  await observer.fn();
  const awakened = calls.filter((call) => call.id === "view-hidden" && call.type === "newPlot");
  assert.equal(awakened.length, 1);
  assert.equal(awakened[0].layout.width, 410);
  assert.equal(awakened[0].layout.height, 220);
  assert.equal(compassSvgs(hiddenParent).length, 1);
  await observer.fn();
  assert.equal(calls.filter((call) => call.id === "view-hidden" && call.type === "newPlot").length, 1);
  const a = MatterVis.mount(elementA, first);
  const b = MatterVis.mount(elementA, second);
  await b.ready;
  assert.equal(a.mounted, false);
  assert.equal(b.mounted, true);
  assert.equal(elementA.data[0].name, "beta");
  assert.equal(MatterVis.get("view-a"), b);
  assert.deepEqual(calls.slice(-3).map(call => call.type), ["newPlot", "purge", "newPlot"]);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
