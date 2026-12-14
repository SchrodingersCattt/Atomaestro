/* Semantic checks for Dash multi-select dropdowns.

The closed control may say "2 selected", and the row container can exist
before the dropdown is mounted. Callers wait until the dropdown for one
group id is operable, open it, and read the options that are actually
selected. Container text is recorded only as a contrast: it is not the
pass condition.
*/
(function (root, factory) {
  const api = factory();
  if (root) root.MatterVisSelectorAssertions = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
  function parseId(id) {
    if (!id || typeof id !== "string" || id.charAt(0) !== "{") return null;
    try {
      return JSON.parse(id);
    } catch (error) {
      return null;
    }
  }

  function dropdownRoot(node) {
    let current = node;
    while (current) {
      if (current.classList && current.classList.contains("dash-dropdown-wrapper")) return current;
      current = current.parentElement || current.parent || null;
    }
    return node;
  }

  function findDropdown(doc, type, groupId) {
    const nodes = doc.querySelectorAll("[id]");
    for (let index = 0; index < nodes.length; index += 1) {
      const parsed = parseId(nodes[index].id);
      if (!parsed) continue;
      if (parsed.type === type && String(parsed.group_id) === String(groupId)) {
        return dropdownRoot(nodes[index]);
      }
    }
    return null;
  }

  function dropdownButton(dropdown) {
    if (!dropdown) return null;
    const tag = String(dropdown.tagName || dropdown.tag || "").toLowerCase();
    if (tag === "button" && dropdown.classList && dropdown.classList.contains("dash-dropdown")) {
      return dropdown;
    }
    return dropdown.querySelector("button.dash-dropdown");
  }

  function optionLabel(option) {
    const text = option.querySelector(".dash-options-list-option-text");
    return (text ? text.textContent : option.textContent || "").trim();
  }

  function optionSelected(option) {
    if (option.getAttribute("aria-selected") === "true") return true;
    if (option.classList && option.classList.contains("selected")) return true;
    const input = option.querySelector("input");
    return !!(input && input.checked);
  }

  function selectedLabels(dropdown) {
    if (!dropdown) return [];
    let options = dropdown.querySelectorAll("[role='option']");
    if ((!options || options.length === 0) && dropdown.ownerDocument) {
      options = dropdown.ownerDocument.querySelectorAll(".dash-dropdown-options [role='option']");
    }
    const labels = [];
    for (let index = 0; index < options.length; index += 1) {
      if (!optionSelected(options[index])) continue;
      const label = optionLabel(options[index]);
      if (label) labels.push(label);
    }
    return labels;
  }

  function sameMembers(actual, expected) {
    const left = (actual || []).map(String).sort();
    const right = (expected || []).map(String).sort();
    if (left.length !== right.length) return false;
    for (let index = 0; index < left.length; index += 1) {
      if (left[index] !== right[index]) return false;
    }
    return true;
  }

  function containerShows(text, letters) {
    const body = String(text || "");
    return (letters || []).every((letter) => body.includes(letter));
  }

  function dropdownOperable(dropdown) {
    const button = dropdownButton(dropdown);
    if (!button) return false;
    if (button.disabled) return false;
    if (button.getAttribute("aria-disabled") === "true") return false;
    return true;
  }

  return {
    parseId: parseId,
    findDropdown: findDropdown,
    dropdownButton: dropdownButton,
    selectedLabels: selectedLabels,
    sameMembers: sameMembers,
    containerShows: containerShows,
    dropdownOperable: dropdownOperable,
  };
});
