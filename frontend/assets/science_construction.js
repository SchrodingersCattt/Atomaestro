/* Editors for typed MCK molecular poses and fragment ports, and native paired files. */
(() => {
    "use strict";
    const make = (tag, text) => {
        const node = document.createElement(tag);
        if (text !== undefined) node.textContent = text;
        return node;
    };
    const field = name => document.getElementById("science-parameter-" + name);
    const notice = msg => { document.getElementById("science-status").textContent = msg; };
    function setParam(name, value) {
        if (window.AtomaestroScienceForms?.setParameter?.(name, value)) return;
        const input = field(name);
        if (!input) throw new Error("Field unavailable: " + name);
        input.value = typeof value === "string" ? value : JSON.stringify(value);
        input.dispatchEvent(new Event("input", {bubbles: true}));
    }
    function action(label, callback) {
        const b = make("button", label);
        b.type = "button";
        b.onclick = async () => {
            try { await callback(); } catch (error) { notice(error.message || String(error)); }
        };
        return b;
    }
    function labeled(parent, text, input) {
        const label = make("label", text);
        label.append(input); parent.append(label);
        input.setAttribute("aria-label", text);
        return input;
    }
    function fileField(parent, text, accept) {
        const input = make("input");
        input.type = "file"; input.accept = accept;
        return labeled(parent, text, input);
    }
    function fileBase64(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(",")[1]);
            reader.onerror = () => reject(new Error("Could not read " + file.name));
            reader.readAsDataURL(file);
        });
    }
    function pairEditor(box, statistical) {
        const native = fileField(box, statistical ? "Average CIF" : "Structure file",
            statistical ? ".cif" : ".cif,.extxyz,.xyz,.vasp,.poscar");
        const side = fileField(box, "Matching MolCrysKit JSON", ".json,application/json");
        box.append(action("Use paired files", async () => {
            const a = native.files[0], b = side.files[0];
            if (!a || !b) throw new Error("Choose both files.");
            if (a.size > 12 * 1024 * 1024 || b.size > 12 * 1024 * 1024)
                throw new Error("A periodic or statistical file may contain up to 12 MiB.");
            const sideText = await b.text();
            JSON.parse(sideText);
            setParam(statistical ? "average_cif" : "structure_base64", statistical ? await a.text() : await fileBase64(a));
            if (statistical) setParam("companion_text", sideText);
            else {
                setParam("sidecar_text", "");
                setParam("sidecar_base64", await fileBase64(b));
            }
            notice(a.name + " + " + b.name);
        }));
    }
    function vector(input, label) {
        const result = input.value.trim().split(/[\s,]+/).map(Number);
        if (result.length !== 3 || !result.every(Number.isFinite)) throw new Error("Enter three numbers for " + label + ".");
        return result;
    }
    function stringInput(parent, label, value) {
        const input = make("input");
        input.type = "text"; input.value = value;
        return labeled(parent, label, input);
    }
    async function poseEditor(box) {
        const site = labeled(box, "Template source site", make("select"));
        const name = stringInput(box, "Template name", "molecule");
        const position = stringInput(box, "Fractional anchor (a, b, c)", "0.25, 0.25, 0.25");
        box.append(action("Add molecular pose", () => {
            if (!site.value || !name.value.trim()) throw new Error("Choose a source site and name the template.");
            const templates = JSON.parse(field("templates").value || "[]");
            const poses = JSON.parse(field("poses").value || "[]");
            const identifier = name.value.trim(), previous = templates.find(t => t.identifier === identifier);
            if (previous && previous.source_site_id !== site.value) throw new Error("Choose a distinct template name.");
            const anchor = vector(position, "fractional anchor");
            if (!previous) templates.push({identifier, source_site_id: site.value});
            poses.push({template: identifier, anchor_fractional: anchor});
            setParam("templates", templates); setParam("poses", poses);
            notice(poses.length + " molecular pose(s)");
        }));
        const id = window.MatterVisCurrentScene?.();
        if (!id) return;
        const url = "/api/v2/science/scenes/" + encodeURIComponent(id);
        const response = await fetch(url);
        if (response.ok) {
            const ctx = await response.json();
            for (const item of ctx.sites || []) site.append(new Option(item.label + " · " + item.site_id, item.site_id));
        }
    }
    function portEditor(box) {
        const templateId = stringInput(box, "Fragment template ID", "point");
        const portId = stringInput(box, "Port ID", "p");
        const coordinate = stringInput(box, "Template port position (Å)", "0, 0, 0");
        box.append(action("Set fragment port", () => {
            const templates = JSON.parse(field("templates").value || "[]");
            const template = templates.find(t => t.template_id === templateId.value.trim());
            const id = portId.value.trim();
            if (!template || !id) throw new Error("Choose a defined fragment template and name its port.");
            template.ports ||= [];
            let port = template.ports.find(p => p.port_id === id);
            if (!port) { port = {port_id: id}; template.ports.push(port); }
            port.position = vector(coordinate, "port");
            setParam("templates", templates); notice(template.template_id + " · " + id);
        }));
    }
    function form(spec, fields) {
        const builders = {
            build_periodic_chains: ["Fragment port editor", portEditor],
            inspect_periodic_bundle: ["Open paired files", el => pairEditor(el, false)],
            construct_molecular_crystal: ["Molecular template and pose", poseEditor],
            construct_statistical_disorder: ["Molecular template and pose", poseEditor],
            select_ordered_realization: ["Open an average and its companion", el => pairEditor(el, true)],
        };
        if (!builders[spec.name] || !fields) return;
        const [title, build] = builders[spec.name], editor = make("details");
        editor.className = "science-advanced-editor"; editor.append(make("summary", title));
        editor.open = ["inspect_periodic_bundle", "select_ordered_realization"].includes(spec.name);
        const rows = make("div"); rows.className = "science-native-fields"; editor.append(rows);
        fields.prepend(editor); Promise.resolve(build(rows)).catch(error => notice(error.message));
    }
    function result(manifest, box, url) {
        const data = manifest.data;
        if (!data.preview_image_member && manifest.kind !== "PeriodicBundle" && manifest.kind !== "StatisticalDisorderModel") return;
        if (!["constructed", "reported"].includes(manifest.status)) return;
        const section = make("section");
        section.className = "science-native-result";
        section.setAttribute("aria-label", "Native construction evidence");
        const memberUrl = member => url + "/members/" + member.split("/").map(encodeURIComponent).join("/");
        if (data.preview_image_member) {
            const img = make("img");
            img.src = memberUrl(data.preview_image_member);
            img.alt = manifest.kind === "PeriodicBundle" ? "Fragment graph in its construction cell" :
                manifest.kind === "StatisticalDisorderModel" ? "Marginal atomic occupancies" : "Symmetry-related molecules by operation";
            section.append(img);
        }
        if (manifest.kind === "PeriodicBundle") {
            section.append(make("h4", "Periodic fragment graph"),
                make("p", "Cycle rank " + data.cycle_rank + " · winding " +
                     data.winding_cycles.map(w => "[" + w.join(", ") + "]").join(", ")));
            const chain = labeled(section, "Inspect chain", make("select")), edges = make("ul");
            const ids = [...new Set(data.segments.map(s => s.chain_id))];
            ids.forEach(id => chain.append(new Option(String(id), String(id))));
            function filter() {
                edges.replaceChildren();
                data.graph_edges.forEach((edge, i) => {
                    if (data.segments[i]?.chain_id === Number(chain.value))
                        edges.append(make("li", edge.left_node + " (" + (edge.left_port || "—") + ") → " +
                             edge.right_node + " (" + (edge.right_port || "—") + ") · [" +
                             edge.right_image_shift.join(", ") + "] · " + edge.rule_id));
                });
            }
            chain.onchange = filter; filter(); section.append(edges);
        }
        for (const layer of data.symmetry_layers || []) {
            const mark = make("span", "● ");
            mark.style.color = layer.color;
            const line = make("span", "Operation " + layer.operation_index + " ");
            line.prepend(mark); section.append(line);
        }
        if (manifest.kind === "StatisticalDisorderModel") {
            section.append(make("h4", "Choose an ordered realization"));
            const choices = {};
            for (const [orbit, alternatives] of Object.entries(data.orbits)) {
                const select = labeled(section, orbit, make("select"));
                select.append(new Option("Choose a state…", ""));
                for (const a of alternatives.filter(a => a.weight > 0))
                    select.append(new Option(a.id + " · " + a.weight + (a.vacancy ? " (vacancy)" : ""), a.id));
                choices[orbit] = select;
            }
            section.append(action("Use selected realization", async () => {
                const selections = Object.fromEntries(Object.entries(choices).map(([k, v]) => [k, v.value]));
                if (Object.values(selections).some(x => !x)) throw new Error("Choose one state for each orbit.");
                const load = async name => {
                    const response = await fetch(memberUrl(name));
                    if (!response.ok) throw new Error("Could not open " + name);
                    return response.text();
                };
                const [cif, companion] = await Promise.all([load(data.projection_member), load(data.sidecar_member)]);
                const cap = document.getElementById("science-capability");
                cap.value = "select_ordered_realization"; cap.dispatchEvent(new Event("change", {bubbles: true}));
                // Closing the previous JSON editor schedules its toggle callback.
                // Keep that callback and the new form on the identical payload.
                document.getElementById("science-json").value = JSON.stringify({
                    average_cif: cif, companion_text: companion, selections,
                });
                setParam("average_cif", cif); setParam("companion_text", companion); setParam("selections", selections);
                notice("Selected realization is ready to preview.");
            }));
        }
        const actions = box.querySelector(".science-actions");
        if (actions) actions.after(section); else box.append(section);
    }
    window.AtomaestroConstruction = {form, result};
})();
