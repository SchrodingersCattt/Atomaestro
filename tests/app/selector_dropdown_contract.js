/* Controllable dropdown fixtures for the selector assertions.

These are not the Dash app. They reproduce the two ways the old container
text check lies, and the two ways a semantic check must still fail.
*/
const assert = require("node:assert/strict");
const api = require("./selector_assertions.js");

function el(tag, attrs, children) {
  const node = {
    tag: tag,
    id: (attrs && attrs.id) || "",
    attrs: attrs || {},
    children: children || [],
    classList: {
      contains(name) {
        return String(node.attrs.class || "").split(/\s+/).includes(name);
      },
    },
    disabled: !!(attrs && attrs.disabled),
    checked: !!(attrs && attrs.checked),
    textContent: "",
  };
  node.children.forEach((child) => {
    child.parent = node;
  });
  node.textContent = node.children.map((child) => child.textContent).join("");
  if (attrs && attrs.text) node.textContent = attrs.text;
  node.getAttribute = (name) => (name in node.attrs ? node.attrs[name] : null);
  node.querySelector = (selector) => node.querySelectorAll(selector)[0] || null;
  node.querySelectorAll = (selector) => {
    const matches = [];
    const visit = (current) => {
      if (current !== node && matchesSelector(current, selector)) matches.push(current);
      current.children.forEach(visit);
    };
    visit(node);
    return matches;
  };
  return node;
}

function matchesSelector(node, selector) {
  if (selector === "[id]") return !!node.id;
  if (selector === "button.dash-dropdown") {
    return node.tag === "button" && node.classList.contains("dash-dropdown");
  }
  if (selector === "[role='option']") return node.getAttribute("role") === "option";
  if (selector === ".dash-options-list-option-text") {
    return node.classList.contains("dash-options-list-option-text");
  }
  if (selector === "input") return node.tag === "input";
  return false;
}

function option(label, selected) {
  return el("label", {role: "option", "aria-selected": selected ? "true" : "false", class: selected ? "dash-options-list-option selected" : "dash-options-list-option"}, [
    el("span", {class: "dash-options-list-option-text", text: label}),
  ]);
}

function dropdown(type, groupId, labels, buttonText) {
  const selected = new Set(labels);
  return el("div", {id: JSON.stringify({type: type, group_id: groupId}), class: "dash-dropdown-wrapper"}, [
    el("button", {class: "dash-dropdown", text: buttonText}, []),
    el("div", {class: "dash-dropdown-options"}, ["C", "O", "N"].map((label) => option(label, selected.has(label)))),
  ]);
}

function row(children) {
  return el("div", {id: "bond-groups-rows-container"}, children.concat([
    el("span", {text: "×"}),
    el("span", {text: "opacity"}),
    el("span", {text: "radius ×"}),
  ]));
}

const target = dropdown("bg-row-elements", "bond-1", ["C", "O"], "2 selected");
const decoy = dropdown("bg-row-elements", "bond-2", [], "C, O");
const compact = row([target, decoy]);
assert.equal(
  api.containerShows("2 selected\nC, O\n×\nopacity\nradius ×", ["C", "O"]),
  true,
  "another rule's visible text must be able to satisfy the old check",
);
assert.equal(api.containerShows("2 selected\n×\nopacity\nradius ×", ["C", "O"]), false);
assert.deepEqual(api.selectedLabels(api.findDropdown(compact, "bg-row-elements", "bond-1")).sort(), ["C", "O"]);
assert.equal(api.sameMembers(api.selectedLabels(api.findDropdown(compact, "bg-row-elements", "bond-2")), ["C", "O"]), false);

const wrong = dropdown("bg-row-elements", "bond-1", ["C", "N"], "2 selected");
assert.equal(api.sameMembers(api.selectedLabels(wrong), ["C", "O"]), false);
assert.equal(api.findDropdown(row([]), "bg-row-elements", "bond-1"), null);
assert.equal(api.dropdownOperable(wrong), true);
const disabled = dropdown("bg-row-elements", "bond-1", ["C", "O"], "2 selected");
disabled.querySelector("button.dash-dropdown").disabled = true;
assert.equal(api.dropdownOperable(disabled), false);

const atom = dropdown("ag-row-elements", "atom-1", ["C"], "C");
assert.equal(api.sameMembers(api.selectedLabels(atom), ["C"]), true);
assert.equal(api.sameMembers(api.selectedLabels(atom), ["C", "O"]), false);

console.log("selector assertion contract ok");
