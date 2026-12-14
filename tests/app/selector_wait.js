/* Wait until one group dropdown is operable and its selected labels match.

Opening the menu is required: a closed multi-select can render "2 selected"
and still hold C and O. The wait fails if those options never become selected.
*/
const path = require("node:path");

const assertionsPath = path.join(__dirname, "selector_assertions.js");

function fail(message) {
  throw new Error(message);
}

async function waitForSelected(page, type, groupId, expected, timeout = 20000) {
  await page.waitForFunction(({ type: wanted, groupId: id }) => {
    const api = window.MatterVisSelectorAssertions;
    return !!(api && api.dropdownOperable(api.findDropdown(document, wanted, id)));
  }, { type: type, groupId: groupId }, { timeout: timeout });
  await page.evaluate(({ type: wanted, groupId: id }) => {
    const dropdown = window.MatterVisSelectorAssertions.findDropdown(document, wanted, id);
    dropdown.querySelector("button.dash-dropdown").click();
  }, { type: type, groupId: groupId });
  try {
    await page.waitForFunction(({ type: wanted, groupId: id, expected: wantedLabels }) => {
      const api = window.MatterVisSelectorAssertions;
      const dropdown = api.findDropdown(document, wanted, id);
      return api.sameMembers(api.selectedLabels(dropdown), wantedLabels);
    }, { type: type, groupId: groupId, expected: expected }, { timeout: timeout });
  } catch (error) {
    const detail = await page.evaluate(({ type: wanted, groupId: id }) => {
      const api = window.MatterVisSelectorAssertions;
      const dropdown = api && api.findDropdown(document, wanted, id);
      return {
        selected: dropdown ? api.selectedLabels(dropdown) : null,
        operable: api ? api.dropdownOperable(dropdown) : false,
        text: dropdown ? dropdown.innerText : null,
      };
    }, { type: type, groupId: groupId });
    fail(
      type + " " + groupId + " selected " + JSON.stringify(detail.selected)
      + ", expected " + JSON.stringify(expected)
      + " operable=" + detail.operable
      + " text=" + JSON.stringify(detail.text),
    );
  }
  await page.keyboard.press("Escape");
}

function delayMountScript(ms) {
  const append = Node.prototype.appendChild;
  const insert = Node.prototype.insertBefore;
  function hold(parent, child, ref) {
    if (!child || child.nodeType !== 1 || !child.classList) return false;
    if (!child.classList.contains("dash-dropdown-wrapper")) return false;
    if (child.dataset && child.dataset.mvDelayArmed) return false;
    if (child.dataset) child.dataset.mvDelayArmed = "1";
    setTimeout(() => {
      if (ref && ref.parentNode === parent) insert.call(parent, child, ref);
      else append.call(parent, child);
    }, ms);
    return true;
  }
  Node.prototype.appendChild = function (child) {
    if (hold(this, child, null)) return child;
    return append.call(this, child);
  };
  Node.prototype.insertBefore = function (child, ref) {
    if (hold(this, child, ref)) return child;
    return insert.call(this, child, ref);
  };
}

module.exports = {
  assertionsPath: assertionsPath,
  waitForSelected: waitForSelected,
  delayMountScript: delayMountScript,
  fail: fail,
};
