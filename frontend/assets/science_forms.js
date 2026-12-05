/* Controls follow the server's versioned schema. Only values the caller
 * supplies travel over the wire, so MolCrysKit retains its own defaults. */
(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  function el(tag, text, attrs = {}) {
    const node = document.createElement(tag);
    if (text !== null && text !== undefined) node.textContent = String(text);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  }
  function button(text, action) {
    const n = el("button", text, {type: "button"});
    n.addEventListener("click", action);
    return n;
  }
  function option(value, title) { return el("option", title, {value}); }
  function caption(field) { return field.replace(/_/g, " ").replace(/\bA\b/g, "Å"); }
  function resolve(schema, root) {
    if (schema.$ref) return resolve(root.$defs[schema.$ref.split("/").pop()], root);
    const choices = schema.anyOf?.filter(item => item.type !== "null");
    if (choices?.length === 1) return {...schema, ...resolve(choices[0], root)};
    return schema;
  }
  const selectionFields = new Set(["sites", "site_ids", "source_site_ids", "source_site_id",
    "molecule_site_ids", "central_site_ids", "ligand_site_ids", "seed_site_id", "instances"]);
  const frequent = new Set(["a", "b", "c", "miller", "layers", "vacuum", "hard_cutoff", "disorder_policy",
    "site_ids", "molecule_site_ids", "profile", "n_frames", "n_images", "method", "selection", "mode"]);
  let currentInputs = new Map();
  function setParameter(name, value) {
    const editor=currentInputs.get(name);
    if (!editor) return false;
    editor.write(value);
    return true;
  }

  function makeEditor(spec, context, getContext) {
    const box = byId("science-fields");
    const raw = byId("science-json"), details = byId("science-json-editor");
    const root = spec.parameters, inputs = new Map();
    currentInputs=inputs;
    let editingJson=false;
    const optional = el("details", null, {class: "science-optional"});
    optional.append(el("summary", "More parameters"));
    box.replaceChildren();
    details.ontoggle=null;
    details.open = false;
    raw.value = "{}";
    for (const [key, original] of Object.entries(root.properties || {})) {
      const schema = resolve(original, root), required = root.required?.includes(key);
      const wrapper = el("div", null, {class: "science-field"});
      const id = "science-parameter-" + key;
      wrapper.append(el("label", caption(key), {for: id}));
      let control;
      if (schema.enum || schema.type === "boolean") {
        control = el("select");
        control.append(option("", "Default"));
        for (const value of schema.enum || [true, false]) control.append(option(JSON.stringify(value), String(value)));
        inputs.set(key, {
          read: () => control.value ? JSON.parse(control.value) : undefined,
          write: v => { control.value = v == null ? "" : JSON.stringify(v); },
        });
      } else if (schema.type === "number" || schema.type === "integer") {
        control = el("input", null, {type: "number", step: schema.type === "integer" ? "1" : "any"});
        if (schema.minimum !== undefined) control.min = schema.minimum;
        if (schema.maximum !== undefined) control.max = schema.maximum;
        inputs.set(key, {
          read: () => control.value === "" ? undefined : Number(control.value),
          write: v => { control.value = v ?? ""; },
        });
      } else if (schema.type === "string") {
        control = schema.format==="multiline" ? el("textarea", null, {rows:"3",spellcheck:"false"}) :
          el("input", null, {type: "text"});
        // Textarea.value normalizes CRLF. A native CIF/sidecar chooser must
        // retain its exact byte-equivalent UTF-8 text until the user edits.
        let literal=null;
        control.addEventListener("input",()=>{literal=null;});
        inputs.set(key, {read: () => literal ?? (control.value || undefined),
          write: v => {literal=schema.format==="multiline" && typeof v==="string" && v.length ? v : null;control.value=v ?? "";}});
      } else {
        control = el("textarea", null, {rows: "1", spellcheck: "false"});
        control.placeholder = schema.type === "array" ? "[]" : "{}";
        inputs.set(key, {
          read: () => {
            if (!control.value.trim()) return undefined;
            try { return JSON.parse(control.value); }
            catch (_) { throw new Error("Enter valid JSON for " + caption(key)); }
          },
          write: v => { control.value = v == null ? "" : JSON.stringify(v); },
        });
      }
      control.id = id;
      control.required = Boolean(required);
      inputs.get(key).write(schema.default);
      if (original.description) {
        control.title = original.description;
        wrapper.append(el("small", original.description));
      }
      wrapper.append(control);
      if (selectionFields.has(key)) {
        const picker = el("select", null, {"aria-label": "Choose a source site for " + caption(key)});
        const fill = rows => {
          picker.replaceChildren(option("", "Choose a source site…"));
          for (const s of rows) picker.append(option(s.site_id, s.label + " · molecule " + s.molecule_index + " · " + s.site_id));
        };
        fill(context.sites);
        const writeSelection = (picks, append) => {
          if (picks.length === 0) return;
          const ids = [...new Set(picks.map(p => p.site_id))];
          const editor = inputs.get(key);
          if (schema.type === "string") editor.write(ids[0]);
          else if (key === "instances") {
            const values = append ? editor.read() || [] : [];
            editor.write([...values, ...picks.map(p => ({site_id: p.site_id, image: p.image}))]);
          } else editor.write([...new Set([...(append ? editor.read() || [] : []), ...ids])]);
        };
        picker.addEventListener("change", () => {
          if (picker.value) writeSelection([{site_id: picker.value, image: [0, 0, 0]}], true);
          picker.value = "";
        });
        const use = button("Use viewport selection", async () => {
          try {
            const state = await getContext("");
            if (!state.selected.length) throw new Error("Pick a source atom or molecule in the viewport first.");
            writeSelection(state.selected, false);
          } catch (error) { byId("science-status").textContent = error.message; }
        });
        wrapper.append(picker, use);
        if (context.matching_sites > context.sites.length) {
          const search = el("input", null, {type: "search", placeholder: "Find a site or molecule"});
          let sequence = 0;
          search.addEventListener("change", async () => {
            const ticket = ++sequence;
            try {
              const found = await getContext(search.value);
              if (ticket === sequence) fill(found.sites);
            } catch (error) { byId("science-status").textContent = error.message; }
          });
          wrapper.insertBefore(search, picker);
        }
      }
      (required || frequent.has(key) || Object.keys(root.properties).length < 5 ? box : optional).append(wrapper);
    }
    if (optional.children.length > 1) box.append(optional);
    function values() {
      const result = {};
      for (const [key, editor] of inputs) {
        const v = editor.read();
        if (v !== undefined) result[key] = v;
      }
      return result;
    }
    function syncEditor() {
      if (details.open === editingJson) return;
      try {
        if (details.open) {
          raw.value = JSON.stringify(values(), null, 2);
        } else {
          const params = JSON.parse(raw.value || "{}");
          for (const [key, editor] of inputs) editor.write(params[key]);
        }
        editingJson = details.open;
        box.hidden = editingJson;
      } catch (error) {
        details.open = editingJson;
        byId("science-status").textContent = error.message;
      }
    }
    // Native toggle fires in a later task. Initialize before a user can
    // paste a recipe or submit the form with the other editor's values.
    details.querySelector("summary").onclick = event => {
      event.preventDefault();
      details.open = !details.open;
      syncEditor();
    };
    details.ontoggle = syncEditor;
    box.hidden = false;
    window.AtomaestroConstruction?.form(spec, box);
    return () => details.open ? JSON.parse(raw.value) : values();
  }
  window.AtomaestroScienceForms = {byId, el, button, option, caption, makeEditor, setParameter};
})();
