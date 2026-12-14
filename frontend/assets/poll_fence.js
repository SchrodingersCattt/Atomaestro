/* Drop a state-poll response that would land on top of a newer edit or tab.

``sync_agent_state`` preserves sidebar drafts it can see in the request, and
it refuses a poll whose browser has already recorded a newer scene or
generation. This script covers the remaining window: the poll request left
the browser, the user then switched tabs or edited, and the response
arrives afterwards. A poll sent while that edit's callback is still
unacknowledged is dropped too, because the server may have answered from
the pre-edit snapshot. Dash would apply that response directly, including
``agent-state-store`` (groups, transforms, polyhedra, selection) and the
shared sidebar. Rewriting the payload to an empty update leaves the newer
interaction in place. The next poll carries the new generation.

A tab click or upload batched into the same request is that interaction's
own sync and must still apply. A scene-tab control sync is tracked by
epoch only: the tab click itself sets the unacked flag, so that flag must
not drop the tab's own response. A later edit bumps the epoch, and the
late sync is dropped so it cannot put the previous controls back.

The selected scene follows the scene-tabs value, not only a pointer on a
tab. The server also writes that value (closing the active tab, an agent
or extension focus). A response that writes it, and the scene-tab sync
request that follows, record the scene without opening an epoch. A poll
is compared with the scene its own request carried. A dropped poll does
not lose the snapshot the server already took: the control stamp did not
advance, so the next poll re-reads the selected scene from live state.

A projection click records the shared ticket: client id and scene
generation, ordered on the server as (client id, scene id, scene
generation). A checklist click still advances the browser generation that
drops a response which left before that click. Projection hydration that
starts after the click, but before the click's own ticket response, is
held the same way: it computed the radio from the pre-click scene.
*/
(function (root) {
  var MODIFIERS = {Shift: 1, Control: 1, Alt: 1, Meta: 1};

  var UNACKED_RELEASE_MS = 800;

  function liveFence() {
    return {
      epoch: Number(root.__mvUiEpoch || 0),
      scene: root.__mvSelectedSceneId ? String(root.__mvSelectedSceneId) : "",
      unacked: Number(root.__mvUnackedEpoch || 0),
    };
  }

  function sceneIdFromNode(node) {
    if (!node || !node.closest) return "";
    var select = node.closest(".tab-select");
    if (select && select.id) {
      try {
        var parsed = JSON.parse(select.id);
        if (parsed && parsed.scene_id) return String(parsed.scene_id);
      } catch (error) {
        /* Pattern ids are JSON; a plain id is handled below. */
      }
    }
    var tab = node.closest("[id^='scene-tab-']");
    if (!tab || !tab.id || tab.id === "scene-tabs") return "";
    if (tab.id.indexOf("scene-tab-close-") === 0) return "";
    if (tab.id.indexOf("scene-tab-label-") === 0) {
      return tab.id.slice("scene-tab-label-".length);
    }
    return tab.id.slice("scene-tab-".length);
  }

  function armUnackedRelease(epoch) {
    if (typeof root.setTimeout !== "function") return;
    root.setTimeout(function () {
      if (Number(root.__mvUnackedEpoch || 0) !== Number(epoch || 0)) return;
      if (Number(root.__mvUserWrites || 0) > 0) return;
      root.__mvUnackedEpoch = 0;
    }, UNACKED_RELEASE_MS);
  }

  function finishUserWrite(startedEpoch) {
    root.__mvUserWrites = Math.max(0, Number(root.__mvUserWrites || 1) - 1);
    if (Number(root.__mvUserWrites || 0) > 0) return;
    if (Number(root.__mvUiEpoch || 0) !== Number(startedEpoch || 0)) return;
    root.__mvUnackedEpoch = 0;
  }

  function noteSelectedScene(sceneId) {
    // Record a selection the page did not start with a pointer. It does not
    // open an epoch: the scene-tab sync for it must still apply.
    if (sceneId === undefined || sceneId === null || sceneId === "") return;
    root.__mvSelectedSceneId = String(sceneId);
  }

  function requestedSceneId(body) {
    // The scene-tabs value Dash sent with this request, as Input or State.
    if (!body || typeof body !== "object") return "";
    var groups = [body.inputs, body.state];
    var group;
    var index;
    var item;
    for (group = 0; group < groups.length; group += 1) {
      if (!Array.isArray(groups[group])) continue;
      for (index = 0; index < groups[group].length; index += 1) {
        item = groups[group][index];
        if (!item || item.id !== "scene-tabs" || item.property !== "value") continue;
        if (item.value === undefined || item.value === null || item.value === "") return "";
        return String(item.value);
      }
    }
    return "";
  }

  function changedSceneTabs(body) {
    var changed = body && typeof body === "object" ? body.changedPropIds || [] : [];
    var index;
    for (index = 0; index < changed.length; index += 1) {
      if (String(changed[index]).split(".")[0] === "scene-tabs") return true;
    }
    return false;
  }

  function writesSceneTabs(body) {
    if (!body || typeof body !== "object") return false;
    var outputs = Array.isArray(body.outputs) ? body.outputs : [];
    var index;
    for (index = 0; index < outputs.length; index += 1) {
      var item = outputs[index];
      if (item && item.id === "scene-tabs" && String(item.property || "").split("@")[0] === "value") return true;
    }
    var rendered = typeof body.output === "string" ? body.output : JSON.stringify(body.output == null ? "" : body.output);
    return rendered.indexOf("scene-tabs.value") !== -1;
  }

  function responseTabValue(payload) {
    var response = payload && payload.response;
    var tabs = response && typeof response === "object" ? response["scene-tabs"] : null;
    if (!tabs || typeof tabs !== "object") return "";
    if (tabs.value === undefined || tabs.value === null || tabs.value === "") return "";
    return String(tabs.value);
  }

  function interactionStoresMounted() {
    // Dash exposes set_props before its layout has registered the Store paths.
    // The two Stores and their acknowledgement sink mount in the same layout.
    return !!(root.document && root.document.getElementById && root.document.getElementById("ui-interaction-sink"));
  }

  function noteInteraction(sceneId) {
    root.__mvUiEpoch = Number(root.__mvUiEpoch || 0) + 1;
    if (sceneId) root.__mvSelectedSceneId = String(sceneId);
    root.__mvUnackedEpoch = root.__mvUiEpoch;
    armUnackedRelease(root.__mvUnackedEpoch);
    if (root.__mvFenceFlush) return;
    root.__mvFenceFlush = true;
    var publish = function () {
      root.__mvFenceFlush = false;
      var clientside = root.dash_clientside;
      if (!clientside || typeof clientside.set_props !== "function" || !interactionStoresMounted()) return;
      if (!root.__mvClientId) {
        root.__mvClientId = "mv-" + Math.random().toString(36).slice(2, 12);
        clientside.set_props("ui-client-id", {data: root.__mvClientId});
      }
      clientside.set_props("ui-interaction-epoch", {data: Number(root.__mvUiEpoch || 0)});
    };
    if (typeof root.Promise === "function") root.Promise.resolve().then(publish);
    else publish();
  }

  function isAgentStatePoll(body) {
    if (!body || typeof body !== "object") return false;
    var changed = body.changedPropIds || [];
    var names = [];
    var index;
    for (index = 0; index < changed.length; index += 1) {
      names.push(String(changed[index]).split(".")[0]);
    }
    if (names.indexOf("agent-state-poll") === -1) return false;
    if (names.indexOf("scene-tabs") !== -1) return false;
    if (names.indexOf("native-upload-sync") !== -1) return false;
    if (names.indexOf("display-defaults-btn") !== -1) return false;
    var rendered = JSON.stringify(body.output == null ? "" : body.output);
    return rendered.indexOf("agent-state-store") !== -1
      && rendered.indexOf("scene-tab-rename-input") !== -1;
  }

  function isBackgroundTick(body) {
    if (!body || typeof body !== "object") return false;
    var changed = body.changedPropIds || [];
    if (!changed.length) return false;
    var prefixes = ["agent-state-poll.", "state-sync-", "perf-log-poll.", "status-dismiss-timer."];
    var index;
    var prop;
    var prefix;
    var matched;
    for (index = 0; index < changed.length; index += 1) {
      prop = String(changed[index]);
      matched = false;
      for (prefix = 0; prefix < prefixes.length; prefix += 1) {
        if (prop.indexOf(prefixes[prefix]) === 0) {
          matched = true;
          break;
        }
      }
      if (!matched) return false;
    }
    return true;
  }

  function isUserWrite(bodyText) {
    if (typeof bodyText !== "string" || !bodyText) return false;
    try {
      return !isBackgroundTick(JSON.parse(bodyText));
    } catch (error) {
      return false;
    }
  }

  function isSceneControlSync(body) {
    if (!body || typeof body !== "object") return false;
    var changed = body.changedPropIds || [];
    var names = [];
    var index;
    for (index = 0; index < changed.length; index += 1) {
      names.push(String(changed[index]).split(".")[0]);
    }
    if (names.indexOf("scene-tabs") === -1) return false;
    if (names.indexOf("agent-state-poll") !== -1) return false;
    if (names.indexOf("native-upload-sync") !== -1) return false;
    var rendered = JSON.stringify(body.output == null ? "" : body.output);
    return rendered.indexOf("material-selector") !== -1
      || rendered.indexOf("display-options") !== -1
      || rendered.indexOf("agent-state-store") !== -1;
  }

  function requestFence(bodyText, live) {
    if (typeof bodyText !== "string" || !bodyText) return null;
    var body;
    try {
      body = JSON.parse(bodyText);
    } catch (error) {
      return null;
    }
    if (!isAgentStatePoll(body)) return null;
    var snapshot = live || liveFence();
    // The server answers for the tab value this request carried.
    var requested = requestedSceneId(body);
    return {
      epoch: Number(snapshot.epoch || 0),
      scene: requested || (snapshot.scene ? String(snapshot.scene) : ""),
      unacked: Number(snapshot.unacked || 0),
    };
  }

  function sceneSyncFence(bodyText, live) {
    if (typeof bodyText !== "string" || !bodyText) return null;
    var body;
    try {
      body = JSON.parse(bodyText);
    } catch (error) {
      return null;
    }
    if (!isSceneControlSync(body)) return null;
    var snapshot = live || liveFence();
    return {
      epoch: Number(snapshot.epoch || 0),
      scene: snapshot.scene ? String(snapshot.scene) : "",
      kind: "scene-sync",
    };
  }

  function responseSceneId(payload) {
    var response = payload && payload.response;
    if (!response || typeof response !== "object") return "";
    var store = response["agent-state-store"];
    var data = store && typeof store === "object" ? store.data : null;
    if (!data || data.scene_id === undefined || data.scene_id === null || data.scene_id === "") return "";
    return String(data.scene_id);
  }

  function pollPayloadIsForeign(tracked, payload, live) {
    // A scene-tab sync is the selection itself. A state poll that answers
    // for a different scene would paint that scene's controls onto the
    // sidebar the browser has already left.
    if (!tracked || tracked.kind === "scene-sync") return false;
    var now = live || liveFence();
    var nowScene = now.scene ? String(now.scene) : "";
    if (!nowScene) return false;
    var answered = responseSceneId(payload);
    return Boolean(answered && answered !== nowScene);
  }

  function responseIsStale(tracked, live) {
    if (!tracked) return false;
    var now = live || liveFence();
    // The tab click sets unacked before its own sync leaves. Drop that
    // response only when a later edit has moved the epoch.
    if (tracked.kind === "scene-sync") {
      return Number(now.epoch || 0) !== Number(tracked.epoch || 0);
    }
    // Sent while an edit or tab callback was still open, or one opened
    // before this response could be applied.
    if (Number(tracked.unacked || 0) > 0) return true;
    if (Number(now.unacked || 0) > 0) return true;
    if (Number(now.epoch || 0) !== Number(tracked.epoch || 0)) return true;
    var thenScene = tracked.scene ? String(tracked.scene) : "";
    var nowScene = now.scene ? String(now.scene) : "";
    return Boolean(thenScene && nowScene && thenScene !== nowScene);
  }

  function requestControlFence(bodyText) {
    var tracked = {
      projection: Number(root.__mvProjectionTickets || 0),
      checklist: Number(root.__mvChecklistTickets || 0),
      ticketWrite: false,
      checklistWrite: false,
    };
    if (typeof bodyText !== "string" || !bodyText) return tracked;
    try {
      var body = JSON.parse(bodyText);
      var changed = (body && body.changedPropIds) || [];
      var index;
      for (index = 0; index < changed.length; index += 1) {
        var name = String(changed[index]).split(".")[0];
        if (name === "view-projection-ticket") tracked.ticketWrite = true;
        if (name === "display-options") tracked.checklistWrite = true;
      }
    } catch (error) {
      /* A non-JSON body still carries the generation snapshot. */
    }
    return tracked;
  }

  function staleControlOutputs(tracked) {
    var none = {projection: false, checklist: false};
    if (!tracked) return none;
    var stripProjection = Number(tracked.projection || 0) < Number(root.__mvProjectionTickets || 0);
    var stripChecklist = Number(tracked.checklist || 0) < Number(root.__mvChecklistTickets || 0);
    var hold = root.__mvProjectionClick || root.__mvProjectionHold;
    if (
      hold
      && !tracked.ticketWrite
      && Number(tracked.projection || 0) >= Number(hold.ticket || 0)
    ) {
      stripProjection = true;
    }
    return {projection: stripProjection, checklist: stripChecklist};
  }

  function omitStaleControls(payload, omit) {
    if (!payload || typeof payload !== "object" || !omit) return payload;
    var copy = {};
    var key;
    for (key in payload) {
      if (Object.prototype.hasOwnProperty.call(payload, key)) copy[key] = payload[key];
    }
    function scrub(bucket) {
      if (!bucket || typeof bucket !== "object" || Array.isArray(bucket)) return bucket;
      var next = {};
      var name;
      for (name in bucket) {
        if (!Object.prototype.hasOwnProperty.call(bucket, name)) continue;
        if (omit.projection && name === "view-projection") continue;
        if (omit.checklist && name === "display-options") continue;
        next[name] = bucket[name];
      }
      return next;
    }
    if (copy.response) copy.response = scrub(copy.response);
    if (copy.sideUpdate) copy.sideUpdate = scrub(copy.sideUpdate);
    return copy;
  }

  function releaseProjectionHold(tracked) {
    if (!tracked || !tracked.holdCounted) return;
    var hold = root.__mvProjectionHold;
    if (!hold || Number(hold.ticket) !== Number(tracked.holdTicket)) return;
    if (tracked.ticketWrite) root.__mvProjectionTicketSeen = true;
    root.__mvProjectionHoldOpens = Math.max(0, Number(root.__mvProjectionHoldOpens || 1) - 1);
    if (root.__mvProjectionTicketSeen && root.__mvProjectionHoldOpens === 0) {
      root.__mvProjectionHold = null;
      root.__mvProjectionTicketSeen = false;
    }
  }

  function blankPollPayload(payload) {
    if (!payload || typeof payload !== "object") return payload;
    var copy = {};
    var key;
    for (key in payload) {
      if (Object.prototype.hasOwnProperty.call(payload, key)) copy[key] = payload[key];
    }
    copy.response = {};
    if (copy.sideUpdate && typeof copy.sideUpdate === "object") copy.sideUpdate = {};
    return copy;
  }

  function install() {
    if (root.__mvPollFenceInstalled) return;
    root.__mvPollFenceInstalled = true;
    var documentRef = root.document;
    if (!documentRef || typeof documentRef.addEventListener !== "function") return;

    // Reserve the scene and ticket at pointerdown, but only wait for a
    // Dash response when the radio actually activates. A cancelled press
    // has no ticket response. A label or touch can click after pointerup.
    var projectionPress = null;
    function releasePress(event) {
      if (!projectionPress || (event && event.pointerId !== projectionPress.id)) return;
      if (root.__mvProjectionClick === projectionPress.click) root.__mvProjectionClick = null;
      var target = event && event.target;
      var input = projectionPress.input;
      var label = target && target.closest && target.closest("label");
      // Keep only the pending activation of this input or its own label.
      // A radio checked by hydration during the press will not change.
      if (!event || event.type !== "pointerup" || input.checked ||
          (target !== input && !(label && label.querySelector("input") === input))) {
        projectionPress = null;
      }
    }
    documentRef.addEventListener("pointercancel", releasePress, true);
    documentRef.addEventListener("pointerup", releasePress, true);
    if (typeof root.addEventListener === "function") {
      root.addEventListener("blur", function () { releasePress(); });
    }
    documentRef.addEventListener("click", function (event) {
      var press = projectionPress;
      if (!press || event.isTrusted === false || event.target !== press.input || !press.input.checked) return;
      projectionPress = null;
      root.__mvProjectionClick = press.click;
      root.__mvProjectionHold = {value: press.click.value, ticket: press.click.ticket};
      root.__mvProjectionHoldOpens = 0;
      root.__mvProjectionTicketSeen = false;
    }, true);

    documentRef.addEventListener("pointerdown", function (event) {
      if (!event || event.isTrusted === false) return;
      var node = event.target;
      if (!node || !node.closest) return;
      if (node.closest("#rightclick-target-fallback")) return;
      if (event.isPrimary !== false) releasePress();
      if (event.isPrimary !== false && !event.button && node.closest("#view-projection")) {
        var label = node.closest("label");
        var input = String(node.tagName || "").toUpperCase() === "INPUT"
          ? node
          : (label && label.querySelector ? label.querySelector("input") : null);
        var chosen = input && input.value ? String(input.value) : "";
        var group = node.closest("#view-projection");
        var checked = group && group.querySelector ? group.querySelector("input:checked") : null;
        var currentValue = checked && checked.value ? String(checked.value) : "";
        if (chosen && !input.disabled && chosen !== currentValue) {
          root.__mvProjectionTickets = Number(root.__mvProjectionTickets || 0) + 1;
          var plot = documentRef.querySelector("#crystal-graph .js-plotly-plot");
          var meta = plot && plot.layout && plot.layout.meta && plot.layout.meta.mattervis_render;
          // The generation belongs to the scene on the canvas, which can
          // still be the previous tab while the selected tab builds.
          root.__mvProjectionClick = {
            value: chosen,
            ticket: root.__mvProjectionTickets,
            scene_generation: meta ? meta.scene_generation : null,
            scene_id: meta && meta.scene_id ? String(meta.scene_id) : "",
            client_id: root.__mvClientId || ""
          };
          projectionPress = {id: event.pointerId, input: input, click: root.__mvProjectionClick};
        }
      }
      if (node.closest("#display-options")) {
        root.__mvChecklistTickets = Number(root.__mvChecklistTickets || 0) + 1;
      }
      noteInteraction(sceneIdFromNode(node));
    }, true);

    documentRef.addEventListener("keydown", function (event) {
      if (!event || event.isTrusted === false || MODIFIERS[event.key]) return;
      releasePress();
      var node = event.target;
      if (!node || !node.closest) return;
      if (!node.closest("input, textarea, select")) return;
      if (node.id === "rightclick-target-fallback") return;
      noteInteraction(null);
    }, true);

    function publishIdentity() {
      if (!interactionStoresMounted()) return false;
      var clientside = root.dash_clientside;
      if (!clientside || typeof clientside.set_props !== "function") return false;
      if (!root.__mvClientId) {
        root.__mvClientId = "mv-" + Math.random().toString(36).slice(2, 12);
      }
      clientside.set_props("ui-client-id", {data: root.__mvClientId});
      clientside.set_props("ui-interaction-epoch", {data: Number(root.__mvUiEpoch || 0)});
      return true;
    }
    if (!publishIdentity() && typeof root.setTimeout === "function") {
      var attempts = 0;
      var timer = root.setInterval(function () {
        attempts += 1;
        if (publishIdentity() || attempts > 40) root.clearInterval(timer);
      }, 250);
    }

    if (typeof root.fetch !== "function" || root.fetch.__mvPollFence) return;
    var originalFetch = root.fetch;
    var wrapped = function (input, init) {
      var url = typeof input === "string" ? input : (input && input.url) || "";
      var bodyText = init && typeof init.body === "string" ? init.body : "";
      var tracked = null;
      var tabWriter = false;
      var controlTracked = null;
      var userWrite = false;
      var userWriteEpoch = 0;
      if (String(url).indexOf("_dash-update-component") !== -1) {
        var live = liveFence();
        var pollTracked = requestFence(bodyText, live);
        tracked = pollTracked || sceneSyncFence(bodyText, live);
        var parsedBody = null;
        if (bodyText.indexOf("scene-tabs") !== -1) {
          try {
            parsedBody = JSON.parse(bodyText);
          } catch (error) {
            parsedBody = null;
          }
        }
        // A request fired by a tab value change carries the new value, set
        // by a click or by the server. That value is now the selection.
        if (changedSceneTabs(parsedBody)) noteSelectedScene(requestedSceneId(parsedBody));
        tabWriter = writesSceneTabs(parsedBody);
        controlTracked = requestControlFence(bodyText);
        if (root.__mvProjectionHold) {
          root.__mvProjectionHoldOpens = Number(root.__mvProjectionHoldOpens || 0) + 1;
          controlTracked.holdCounted = true;
          controlTracked.holdTicket = root.__mvProjectionHold.ticket;
        }
        // A scene-tab sync is tracked and is also the tab click's own
        // write. Polls stay excluded so a mixed poll cannot release the
        // unacked flag early.
        if (!pollTracked && isUserWrite(bodyText)) {
          userWrite = true;
          userWriteEpoch = Number(live.epoch || 0);
          root.__mvUserWrites = Number(root.__mvUserWrites || 0) + 1;
        }
      }
      var pending = originalFetch.apply(this, arguments);
      // Epoch 0 is the real first generation. A truthiness check would
      // count that callback and never release it, and every later edit
      // would leave the fence shut. State polls are what copy a server
      // projection onto the radio and refresh the controls stamp, so a
      // stuck fence drops those payloads for the rest of the page.
      if (userWrite && pending && typeof pending.then === "function") {
        var startedEpoch = userWriteEpoch;
        pending = pending.then(function (response) {
          finishUserWrite(startedEpoch);
          return response;
        }, function (error) {
          finishUserWrite(startedEpoch);
          throw error;
        });
      } else if (userWrite) {
        finishUserWrite(userWriteEpoch);
      }
      if (tabWriter && pending && typeof pending.then === "function") {
        // Dash applies a server-written tab value as soon as this response
        // lands. Later polls answer for that scene.
        pending = pending.then(function (response) {
          if (!response || typeof response.clone !== "function") return response;
          return response.clone().json().then(function (payload) {
            noteSelectedScene(responseTabValue(payload));
            return response;
          }, function () {
            return response;
          });
        });
      }
      if (!controlTracked || !pending || typeof pending.then !== "function") {
        if (controlTracked && controlTracked.holdCounted) releaseProjectionHold(controlTracked);
        return pending;
      }
      var fenceTracked = tracked;
      return pending.then(function (response) {
        function finish(value) {
          releaseProjectionHold(controlTracked);
          return value;
        }
        if (!response || typeof response.clone !== "function") return finish(response);
        return response.clone().json().then(function (payload) {
          var live = liveFence();
          var omit = staleControlOutputs(controlTracked);
          // A poll answered for another scene is as stale as one an edit outran.
          var stale = fenceTracked && (
            responseIsStale(fenceTracked, live) || pollPayloadIsForeign(fenceTracked, payload, live)
          );
          if (!stale && !omit.projection && !omit.checklist) return finish(response);
          var headers = new root.Headers(response.headers);
          headers.delete("content-length");
          headers.delete("content-encoding");
          var body = stale ? blankPollPayload(payload) : omitStaleControls(payload, omit);
          return finish(new root.Response(JSON.stringify(body), {
            status: response.status,
            statusText: response.statusText,
            headers: headers,
          }));
        }, function () {
          return finish(response);
        });
      }, function (error) {
        releaseProjectionHold(controlTracked);
        throw error;
      });
    };
    wrapped.__mvPollFence = true;
    root.fetch = wrapped;
  }

  var api = {
    noteInteraction: noteInteraction,
    noteSelectedScene: noteSelectedScene,
    requestedSceneId: requestedSceneId,
    changedSceneTabs: changedSceneTabs,
    writesSceneTabs: writesSceneTabs,
    responseTabValue: responseTabValue,
    sceneIdFromNode: sceneIdFromNode,
    isAgentStatePoll: isAgentStatePoll,
    requestFence: requestFence,
    sceneSyncFence: sceneSyncFence,
    responseSceneId: responseSceneId,
    pollPayloadIsForeign: pollPayloadIsForeign,
    responseIsStale: responseIsStale,
    blankPollPayload: blankPollPayload,
    requestControlFence: requestControlFence,
    staleControlOutputs: staleControlOutputs,
    omitStaleControls: omitStaleControls,
    isUserWrite: isUserWrite,
    finishUserWrite: finishUserWrite,
    install: install,
  };
  root.MatterVisPollFence = api;
  install();
})(typeof window !== "undefined" ? window : globalThis);
