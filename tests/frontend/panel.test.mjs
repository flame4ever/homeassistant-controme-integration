// Offline tests of the panel logic. Run with: node --test "tests/frontend/*.test.mjs"
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  DEFAULT_DURATION,
  REVIEW_SLOTS,
  SCALE_MIN,
  SCALE_MAX,
  chartRange,
  formatCountdown,
  roomActivity,
  runningRaise,
  FRAMES,
  PERIOD_HOURS,
  DEFAULT_PERIOD,
  periodAxisStep,
  periodSlots,
  periodSlotMs,
  coolingFrames,
  historyWindow,
  HOUR_MS,
  validPeriod,
  SLOTS,
  SLOT_MS,
  WRITE_IDLE,
  areaPaths,
  axisTicks,
  clampToStep,
  ContromePanel,
  foldState,
  afterTemporary,
  raiseBase,
  DRAG_THRESHOLD_PX,
  collectRooms,
  dragValue,
  errorText,
  steppedValue,
  effectiveTarget,
  groupFloors,
  visibleRooms,
  meanPerFrame,
  ratioFromValue,
  scalePercent,
  sidebarHidden,
  sliderRange,
  SCHEDULE_COPY_TARGETS,
  copyDay,
  emptyWeek,
  importSources,
  pushOutcome,
  pushProblem,
  pushTargets,
  newPoint,
  normalizeSchedule,
  scheduleNext,
  scheduleProblem,
  zonedParts,
  withoutRoomPrefix,
  stateNumber,
  statisticsToSlots,
  toNumber,
  valueFromRatio,
  writeReducer,
} from "../../custom_components/controme/frontend/controme-panel.js";

const SOURCE_URL = new URL("../../custom_components/controme/frontend/controme-panel.js", import.meta.url);
const PREVIEW_URL = new URL("../panel_preview.html", import.meta.url);

test("scale: 15-30 °C, clamped below and above", () => {
  assert.equal(scalePercent(15), 0);
  assert.equal(scalePercent(30), 100);
  assert.ok(Math.abs(scalePercent(22) - 46.667) < 0.01);
  assert.equal(scalePercent(12.2), 0);
  assert.equal(scalePercent(35), 100);
  assert.equal(scalePercent(null), null);
  assert.equal(scalePercent(undefined), null);
  // The measured 55.7 px per Kelvin on the 836 px bar
  assert.ok(Math.abs((836 * scalePercent(20.7)) / 100 - 317.7) < 0.5);
});

test("effective target: target minus offset", () => {
  assert.equal(effectiveTarget(22, 0.8), 21.2);
  assert.equal(effectiveTarget(19, 0.7), 18.3);
  assert.equal(effectiveTarget(20, -0.3), 20.3);
  assert.equal(effectiveTarget(22, null), null);
  assert.equal(effectiveTarget(null, 0.8), null);
});

test("clamping and rounding to 0.5", () => {
  assert.equal(clampToStep(21.3, 21, 26), 21.5);
  assert.equal(clampToStep(21.2, 21, 26), 21);
  assert.equal(clampToStep(20, 21, 26), 21);
  assert.equal(clampToStep(27, 21, 26), 26);
  // A target that is not on a step stays inside the range
  assert.equal(clampToStep(21.3, 21.3, 26.3), 21.5);
  assert.equal(clampToStep(30.4, 21, 30), 30);
});

test("slider range: current target up to +5 K, at most 30", () => {
  assert.deepEqual(sliderRange(21), { min: 21, max: 26 });
  assert.deepEqual(sliderRange(27, 30), { min: 27, max: 30 });
  assert.deepEqual(sliderRange(30, 30), { min: 30, max: 30 });
  assert.deepEqual(sliderRange(21, 23), { min: 21, max: 23 });
  assert.equal(sliderRange(null), null);
  assert.equal(ratioFromValue(23.5, { min: 21, max: 26 }), 0.5);
  assert.equal(ratioFromValue(21, { min: 21, max: 21 }), 0);
  assert.equal(valueFromRatio(0.5, { min: 21, max: 26 }), 23.5);
  assert.equal(valueFromRatio(2, { min: 21, max: 26 }), 26);
  assert.equal(valueFromRatio(-1, { min: 21, max: 26 }), 21);
});

const CONTEXT = { allowed: true, available: true, busy: false, base: 21, min: 21, max: 26, duration: DEFAULT_DURATION };

function run(events, context = CONTEXT, start = WRITE_IDLE) {
  let state = start;
  const sends = [];
  for (const event of events) {
    const result = writeReducer(state, event, context);
    state = result.state;
    if (result.send) sends.push(result.send);
  }
  return { state, sends };
}

test("targets outside the grid: arrows go to the next grid value, back to the target", () => {
  assert.equal(steppedValue(23.3, 0.5, 23.3, 28.3), 23.5);
  assert.equal(steppedValue(23.5, 0.5, 23.3, 28.3), 24);
  assert.equal(steppedValue(23.5, -0.5, 23.3, 28.3), 23.3);
  assert.equal(steppedValue(23.3, -0.5, 23.3, 28.3), 23.3);
  assert.equal(steppedValue(28, 0.5, 23.3, 28.3), 28);
  assert.equal(steppedValue(21, 0.5, 21, 26), 21.5);
  assert.equal(steppedValue(26, 0.5, 21, 26), 26);
  const off = { allowed: true, available: true, busy: false, base: 23.3, min: 23.3, max: 28.3, duration: 120 };
  assert.equal(writeReducer(WRITE_IDLE, { type: "step", delta: 0.5 }, off).state.value, 23.5);
  // Back at the target releasing opens nothing
  const back = run([{ type: "step", delta: 0.5 }, { type: "step", delta: -0.5 }, { type: "release" }], off);
  assert.equal(back.state.phase, "idle");
});

test("targets outside the grid: the start of the slider stays the target", () => {
  const range = { min: 23.3, max: 28.3 };
  assert.equal(valueFromRatio(0, range), 23.3);
  assert.equal(dragValue(0, 0, 270, range), 23.3);
  assert.equal(valueFromRatio(0.04, range), 23.5);
  assert.equal(dragValue(0, 54, 270, range), 24.5);
  assert.equal(dragValue(0.5, -500, 270, range), 23.3);
  assert.ok(DRAG_THRESHOLD_PX >= 3);
});

test("temporary state: a raise starts from the permanent target, cannot be stacked", () => {
  assert.equal(raiseBase(23, 21, true), 21);
  assert.equal(raiseBase(23, 21, null), 21);
  assert.equal(raiseBase(23, 21, false), 23, "no temporary value runs");
  assert.equal(raiseBase(23, null, null), 23, "tested firmware: as before");
  const range = sliderRange(raiseBase(23, 21, true));
  assert.deepEqual(range, { min: 21, max: 26 });
  const context = { allowed: true, available: true, busy: false, base: 23, min: 21, max: 26, duration: 120 };
  // Still at the running value: unchanged, nothing to confirm
  assert.equal(run([{ type: "drag", value: 23 }, { type: "release" }], context).state.phase, "idle");
  assert.deepEqual(run([{ type: "drag", value: 26 }, { type: "release" }, { type: "confirm" }], context).sends, [{ temperature: 26, duration: 120 }]);
  // Above the limit counted from the permanent target nothing is sent
  const above = { phase: "confirm", value: 28 };
  assert.equal(writeReducer(above, { type: "confirm" }, context).send, null);
  assert.equal(writeReducer(WRITE_IDLE, { type: "step", delta: 0.5 }, context).state.value, 23.5);
  // A raise above the range starts from the end of the range
  const high = { ...context, base: 28 };
  assert.equal(writeReducer(WRITE_IDLE, { type: "step", delta: -0.5 }, high).state.value, 25.5);
});

test("temporary state: Danach only with real values", () => {
  const now = Date.UTC(2026, 9, 15, 8, 0);
  const until = new Date(now + 3600000).toISOString();
  assert.deepEqual(afterTemporary(21, until, true, now), { temperature: 21, end: now + 3600000 });
  assert.deepEqual(afterTemporary(21, until, null, now), { temperature: 21, end: now + 3600000 });
  for (const [permanent, end, mode] of [
    [null, until, true],
    [21, null, true],
    [21, "", true],
    [21, "bald", true],
    [21, until, false],
    [21, new Date(now - 1000).toISOString(), true],
    [undefined, undefined, undefined],
  ]) {
    assert.equal(afterTemporary(permanent, end, mode, now), null, JSON.stringify([permanent, end, mode]));
  }
});

test("temporary state: rooms read the attributes, none of them changes nothing", () => {
  const entity = { entity_id: "climate.a", device_id: "d", platform: "controme" };
  const hass = (attributes) => ({
    entities: { "climate.a": entity },
    devices: { d: { name: "A" } },
    states: { "climate.a": { state: "heat", attributes: { temperature: 23, ...attributes } } },
  });
  const [plain] = collectRooms(hass({}));
  assert.deepEqual([plain.temporaryMode, plain.temporaryUntil, plain.permanentTarget], [null, null, null]);
  assert.equal(raiseBase(plain.target, plain.permanentTarget, plain.temporaryMode), 23);
  const [running] = collectRooms(hass({ temporary_mode: true, temporary_until: "2026-10-15T15:30:00+00:00", permanent_target_temperature: 21 }));
  assert.deepEqual([running.temporaryMode, running.temporaryUntil, running.permanentTarget], [true, "2026-10-15T15:30:00+00:00", 21]);
});

test("the write commands of the panel; no decorative chevrons", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.ok(source.includes("controme/panel/${result.send.action}_temporary_temperature"));
  assert.ok(!source.includes("callService"));
  assert.ok(!source.includes("nav-chevron"));
  assert.ok(source.includes(".confirm-actions .confirm-no::after { inset: -5px 0; }"));
  assert.ok(source.includes('closest(".confirm").scrollIntoView({ block: "nearest" })'));
  const readme = readFileSync(new URL("../../README.md", import.meta.url), "utf8");
  assert.ok(readme.includes("also later without a reload"));
});

function panelForKeys(states) {
  const panel = Object.create(ContromePanel.prototype);
  const dispatched = [];
  Object.assign(panel, {
    _write: new Map(states),
    _drag: null,
    _frame: null,
    _playFrame: null,
    _pendingTimers: new Map(),
    _renders: 0,
    _render() { this._renders += 1; },
    _dispatchWrite(entityId, event) { dispatched.push([entityId, event.type]); this._write.delete(entityId); },
  });
  panel._globalKey = (event) => panel._onGlobalKey(event);
  return { panel, dispatched };
}

test("Escape cancels an open confirmation wherever the focus is, nothing else", () => {
  const { panel, dispatched } = panelForKeys([
    ["climate.a", { phase: "confirm", value: 22 }],
    ["climate.b", { phase: "drag", value: 23 }],
    ["climate.c", { phase: "pending", value: 24 }],
  ]);
  panel._onGlobalKey({ key: "Enter" });
  assert.deepEqual(dispatched, []);
  panel._onGlobalKey({ key: "Escape" });
  assert.deepEqual(dispatched, [["climate.a", "cancel"], ["climate.b", "cancel"]]);
  assert.equal(panel._renders, 1);
  panel._onGlobalKey({ key: "Escape" });
  assert.equal(panel._renders, 1, "nothing open, nothing to do");
});

test("the Escape listener is removed on disconnect", () => {
  const { panel } = panelForKeys([]);
  const listeners = new Set();
  const originals = [globalThis.addEventListener, globalThis.removeEventListener, globalThis.requestAnimationFrame];
  globalThis.addEventListener = (type, listener) => listeners.add(`${type}`) && (panel._seen1 = listener);
  globalThis.removeEventListener = (type, listener) => {
    assert.equal(listener, panel._globalKey);
    listeners.delete(`${type}`);
  };
  globalThis.requestAnimationFrame = () => 1;
  try {
    panel.connectedCallback();
    assert.ok(listeners.has("keydown"));
    assert.equal(panel._seen1, panel._globalKey);
    panel._frame = null;
    panel.disconnectedCallback();
    assert.ok(!listeners.has("keydown"));
  } finally {
    [globalThis.addEventListener, globalThis.removeEventListener, globalThis.requestAnimationFrame] = originals;
  }
});

test("errors: translated by the integration, one source for panel and services", () => {
  const texts = {
    "component.controme.exceptions.panel_write_not_allowed.message": "Nicht freigegeben",
    "component.controme.exceptions.write_failed.message": "Fehler {error}",
    "component.controme.exceptions.panel_unauthorized.message": "Keine Berechtigung",
  };
  const localize = (key, placeholders) => (texts[key] ?? "").replace("{error}", placeholders?.error ?? "");
  const err = { code: "home_assistant_error", message: "Not allowed", translation_domain: "controme", translation_key: "panel_write_not_allowed" };
  assert.equal(errorText(err, localize), "Nicht freigegeben");
  assert.equal(errorText({ ...err, translation_key: "write_failed", translation_placeholders: { error: "HTTP 500" } }, localize), "Fehler HTTP 500");
  assert.equal(errorText({ code: "unauthorized", message: "Unauthorized" }, localize), "Keine Berechtigung");
  // Not loaded or not translated: the message of the server
  assert.equal(errorText(err, null), "Not allowed");
  assert.equal(errorText({ ...err, translation_key: "other" }, localize), "Not allowed");
  assert.equal(errorText({ code: "unknown" }, localize), "");
  assert.equal(errorText(undefined, localize), "");
});

test("no own dictionary of error texts, and every key exists in both languages", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.ok(!source.includes("errors:"), "errors come from the translations of the integration");
  assert.ok(source.includes('loadBackendTranslation("exceptions", "controme")'));
  for (const language of ["en", "de"]) {
    const url = new URL(`../../custom_components/controme/translations/${language}.json`, import.meta.url);
    const { exceptions } = JSON.parse(readFileSync(url, "utf8"));
    for (const key of ["panel_not_a_room", "panel_entry_not_loaded", "panel_room_unavailable", "panel_write_not_allowed", "panel_unauthorized"]) {
      assert.ok(exceptions[key]?.message, `${language}: ${key}`);
    }
  }
});

test("layout: height without the safe area, touch areas on phones", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.ok(source.includes("calc(100dvh - var(--safe-area-inset-top, 0px) - var(--safe-area-inset-bottom, 0px))"));
  assert.ok(!/height: 100dvh/.test(source));
  const touch = source.slice(source.indexOf("const TOUCH_CSS"), source.indexOf("const STYLE"));
  for (const selector of [".floor-title::after", ".floor-action::after", ".play-button::after", ".tl-link::after", ".tl-progress::after"]) {
    assert.ok(touch.includes(selector), selector);
  }
  assert.ok(touch.includes("max-width: 869px"));
  // The logo is a file of the integration itself, never an address outside Home Assistant
  assert.ok(source.includes('const LOGO_URL = new URL("logo.png", import.meta.url).href;'));
  assert.ok(source.includes('<img class="topbar-logo" src="${escapeHtml(LOGO_URL)}" alt="Controme"'));
  assert.ok(!/https?:\/\/(?!www\.w3\.org)/.test(source.replace(/\/\/.*$/gm, "")), "no external address in the panel");
  // One view for everybody: no switch between a simple and an advanced mode, cards start open
  assert.ok(!source.includes("mode-toggle") && !source.includes('data-action="mode"'));
  assert.ok(source.includes("const views = [VIEW_ROOMS, VIEW_PRO, VIEW_TIMELAPSE];"));
  assert.ok(source.includes("return this._expanded.get(room.key) ?? true;"));
  assert.ok(touch.includes(".tl-area, .tl-axis { pointer-events: none; }"), "nothing covers the timeline");
});

test("a click without movement opens nothing", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  const down = source.slice(source.indexOf("  _onPointerDown(event)"), source.indexOf("  _onPointerMove(event)"));
  assert.ok(!down.includes("_moveDrag"), "pressing alone does not change the value");
  const up = source.slice(source.indexOf("  _onPointerUp(event)"), source.indexOf("  _onPointerCancel(event)"));
  assert.ok(up.includes('if (moved) this._dispatchWrite(entityId, { type: "release" })'));
});

test("write UI: only confirm sends, with the value and the duration", () => {
  const { state, sends } = run([{ type: "drag", value: 22.5 }, { type: "release" }, { type: "confirm" }]);
  assert.deepEqual(sends, [{ temperature: 22.5, duration: 120 }]);
  assert.equal(state.phase, "sending");
});

test("write UI: releasing, keyboard, cancel, escape and timeouts never send", () => {
  const paths = [
    [{ type: "drag", value: 22.5 }],
    [{ type: "drag", value: 22.5 }, { type: "release" }],
    [{ type: "drag", value: 22.5 }, { type: "release" }, { type: "timeout" }],
    [{ type: "drag", value: 22.5 }, { type: "release" }, { type: "cancel" }, { type: "confirm" }],
    [{ type: "drag", value: 22.5 }, { type: "cancel" }, { type: "confirm" }],
    [{ type: "step", delta: 0.5 }, { type: "step", delta: 0.5 }],
    [{ type: "step", delta: 0.5 }, { type: "release" }],
    [{ type: "step", delta: 0.5 }, { type: "release" }, { type: "cancel" }],
    [{ type: "confirm" }],
    [{ type: "release" }, { type: "confirm" }],
    [{ type: "timeout" }, { type: "target", value: 22 }, { type: "sent" }],
  ];
  for (const events of paths) {
    assert.deepEqual(run(events).sends, [], JSON.stringify(events));
  }
});

test("write UI: unchanged value gives no confirmation", () => {
  const { state, sends } = run([{ type: "drag", value: 21 }, { type: "release" }, { type: "confirm" }]);
  assert.equal(state.phase, "idle");
  assert.deepEqual(sends, []);
});

test("write UI: locked or unavailable rooms and a running request never send", () => {
  const drag = [{ type: "drag", value: 22 }, { type: "release" }, { type: "confirm" }];
  assert.deepEqual(run(drag, { ...CONTEXT, allowed: false }).sends, []);
  assert.deepEqual(run(drag, { ...CONTEXT, available: false }).sends, []);
  assert.deepEqual(run(drag, { ...CONTEXT, busy: true }).sends, []);
  // Became unavailable or locked while the confirmation was open
  for (const change of [{ allowed: false }, { available: false }, { base: 22 }, { max: 21.5 }, { duration: undefined }]) {
    const open = run([{ type: "drag", value: 22 }, { type: "release" }]).state;
    assert.equal(open.phase, "confirm");
    assert.deepEqual(writeReducer(open, { type: "confirm" }, { ...CONTEXT, ...change }).send, null, JSON.stringify(change));
  }
});

test("write UI: pending until the state matches or the timeout, errors show once", () => {
  let result = run([{ type: "drag", value: 22 }, { type: "release" }, { type: "confirm" }, { type: "sent" }]);
  assert.equal(result.state.phase, "pending");
  // No second send while sending or pending
  assert.equal(writeReducer(result.state, { type: "confirm" }, CONTEXT).send, null);
  assert.equal(writeReducer(result.state, { type: "drag", value: 23 }, CONTEXT).state.phase, "pending");
  assert.equal(writeReducer(result.state, { type: "target", value: 21 }, CONTEXT).state.phase, "pending");
  assert.equal(writeReducer(result.state, { type: "target", value: 22 }, CONTEXT).state.phase, "idle");
  assert.equal(writeReducer(result.state, { type: "timeout" }, CONTEXT).state.phase, "idle");
  result = run([{ type: "drag", value: 22 }, { type: "release" }, { type: "confirm" }, { type: "failed", message: "no" }]);
  assert.deepEqual(result.state, { phase: "error", message: "no" });
  // An error is not repeated
  assert.equal(writeReducer(result.state, { type: "confirm" }, CONTEXT).send, null);
  assert.equal(writeReducer(result.state, { type: "cancel" }, CONTEXT).state.phase, "idle");
});

test("rooms come from the registry, also after a rename", () => {
  const hass = {
    entities: {
      "climate.any_name": { entity_id: "climate.any_name", device_id: "d1", platform: "controme" },
      "sensor.a": { entity_id: "sensor.a", device_id: "d1", platform: "controme", translation_key: "current" },
      "sensor.b": { entity_id: "sensor.b", device_id: "d1", platform: "controme", translation_key: "return" },
      "sensor.b_2": { entity_id: "sensor.b_2", device_id: "d1", platform: "controme", translation_key: "return" },
      "sensor.out_10": { entity_id: "sensor.out_10", device_id: "d1", platform: "controme", translation_key: "output" },
      "sensor.out_9": { entity_id: "sensor.out_9", device_id: "d1", platform: "controme", translation_key: "output" },
      "climate.other": { entity_id: "climate.other", device_id: "d2", platform: "other" },
      "sensor.hub": { entity_id: "sensor.hub", device_id: "hub", platform: "controme", translation_key: "scenes" },
    },
    devices: { d1: { name: "Bad", name_by_user: "Mein Bad" } },
    states: {
      "climate.any_name": { state: "heat", attributes: { current_temperature: 21, temperature: 22, floor_id: 3, floor_index: 2, floor_name: "OG", room_id: 7, room_icon: "dusche", outputs: { 6: 0 } } },
      "sensor.a": { state: "21.44", attributes: {} },
    },
  };
  const [room, ...rest] = collectRooms(hass);
  assert.equal(rest.length, 0);
  assert.equal(room.name, "Bad", "the name from Controme, not a rename in Home Assistant");
  assert.equal(room.haName, "Mein Bad");
  // Entity names carry the renamed room in front, the panel still cuts it off
  assert.equal(withoutRoomPrefix("Mein Bad Rücklauf 1", room), "Rücklauf 1");
  assert.equal(withoutRoomPrefix("Bad Rücklauf 1", room), "Rücklauf 1");
  assert.equal(withoutRoomPrefix("Badewanne", room), "Badewanne", "only a whole name in front");
  assert.equal(withoutRoomPrefix(undefined, room), "");
  assert.equal(withoutRoomPrefix("Bad Rücklauf", { name: "Bad", haName: null }), "Rücklauf");
  assert.equal(room.climateId, "climate.any_name");
  assert.equal(room.sensors.current, "sensor.a");
  assert.deepEqual(room.returns, ["sensor.b", "sensor.b_2"]);
  assert.deepEqual(room.outputSensors, ["sensor.out_9", "sensor.out_10"]);
  assert.deepEqual(room.outputs, { 6: 0 });
  assert.equal(stateNumber(hass, "sensor.a"), 21.44);
  assert.equal(stateNumber(hass, "sensor.b"), null);
  assert.equal(room.available, true);
});

test("floors keep the order of /temps/, unknown floors come last", () => {
  const room = (floorId, floorIndex, roomId) => ({ floorId, floorIndex, roomId, floorName: `F${floorId}`, name: `R${roomId}` });
  const floors = groupFloors([room(9, 1, 10), room(9, 1, 2), room(3, 0, 1), room(null, null, 5)]);
  assert.deepEqual(floors.map((floor) => floor.name), ["F3", "F9", "Fnull"]);
  assert.deepEqual(floors[1].rooms.map((r) => r.roomId), [2, 10]);
});

test("time-lapse: statistics go into their slots, gaps stay open", () => {
  const start = Date.UTC(2026, 9, 14, 8, 0);
  const slots = statisticsToSlots(
    [
      { start, mean: 20 },
      { start: start + 2 * SLOT_MS, mean: 21 },
      { start: new Date(start + 3 * SLOT_MS).toISOString(), mean: 22 },
      { start: start - SLOT_MS, mean: 19 },
      { start: start + SLOTS * SLOT_MS, mean: 23 },
      { start: start + 4 * SLOT_MS, mean: null },
    ],
    start
  );
  assert.equal(slots.length, FRAMES);
  assert.deepEqual(slots.slice(0, 5), [20, null, 21, 22, null]);
  assert.equal(slots.filter((value) => value !== null).length, 3);
  assert.equal(slots[FRAMES - 1], null, "the last frame comes from the live state");
  assert.deepEqual(statisticsToSlots(undefined, start), new Array(FRAMES).fill(null));
});

test("time-lapse: mean only of the values that exist", () => {
  const series = (...values) => [...values, ...new Array(FRAMES - values.length).fill(null)];
  const means = meanPerFrame([series(0, 50, null, null), series(100, null, 20, null)]);
  assert.deepEqual(means.slice(0, 4), [50, 50, 20, null]);
  assert.deepEqual(meanPerFrame([]).slice(0, 2), [null, null]);
});

test("time-lapse: gaps split the area, nothing is interpolated", () => {
  assert.deepEqual(areaPaths([null, null]), { fill: "", line: "" });
  const { fill, line } = areaPaths([0, 100, null, 50, 25, null, 10]);
  assert.equal(line, "M0 100.0L1 0.0M3 50.0L4 75.0");
  assert.equal(fill.split("Z").length - 1, 2);
  // A single value between gaps has no width
  assert.ok(!line.includes("M6"));
  assert.ok(areaPaths([500, -5]).line.startsWith("M0 0.0L1 100.0"), "percent is clamped");
});

test("time-lapse: axis every 6 hours, a new day shows the weekday", () => {
  const start = new Date(2026, 9, 14, 9, 20).getTime();
  const ticks = axisTicks(start, () => "Do", (date) => `${date.getHours()}:00`);
  assert.deepEqual(ticks.map((tick) => tick.label), ["12:00", "18:00", "Do", "6:00"]);
  assert.ok(Math.abs(ticks[0].percent - 11.1) < 0.1);
  assert.ok(ticks.every((tick) => tick.percent > 0 && tick.percent < 100));
});

test("numbers: only real numbers", () => {
  assert.equal(toNumber("21.5"), 21.5);
  assert.equal(toNumber(0), 0);
  for (const value of [null, undefined, "", "unavailable", true, NaN, Infinity, []]) {
    assert.equal(toNumber(value), null, String(value));
  }
});

test("the only writing command is sent from the confirmation", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  const sends = source.split('type: "controme/panel/set_temporary_temperature"').length - 1;
  assert.equal(sends, 1);
  const confirmWrite = source.slice(source.indexOf("async _confirmWrite"), source.indexOf("/** End the"));
  assert.ok(confirmWrite.includes("controme/panel/set_temporary_temperature"));
  assert.ok(confirmWrite.includes("result?.send"), "sends only what the state machine returns");
  assert.equal(source.split("_confirmWrite(").length - 1, 2, "defined once and called once");
  assert.ok(source.includes('case "write-confirm":'));
  // Pointer and keyboard handlers only run events that cannot send
  const handlers = source.slice(source.indexOf("  _onKeyDown(event)"), source.indexOf("  _cancelDrag()"));
  assert.ok(!handlers.includes('type: "confirm"'));
  assert.ok(!handlers.includes("callWS"));
});

test("the menu button stays reachable with a hidden sidebar", () => {
  assert.equal(sidebarHidden({ dockedSidebar: "always_hidden" }), true);
  assert.equal(sidebarHidden({ dockedSidebar: "docked" }), false);
  assert.equal(sidebarHidden({ dockedSidebar: "auto" }), false);
  assert.equal(sidebarHidden({}), false);
  assert.equal(sidebarHidden(undefined), false);
});

test("the header of the panel leads back to Home Assistant for every user", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  const foot = source.slice(source.indexOf('<header class="topbar">'), source.indexOf("</header>"));
  assert.ok(foot.includes('data-action="open-home"'));
  // Only the configuration is limited to admins
  assert.ok(foot.indexOf("is_admin") < foot.indexOf("open-config"));
  const withoutAdmin = foot.replace(/\$\{user\?\.is_admin \? `[\s\S]*?` : ""\}/g, "");
  assert.ok(withoutAdmin.includes('data-action="open-home"'));
  assert.ok(!withoutAdmin.includes('data-action="open-config"'));
});

test("dragging the slider finds the target value of the card, old links still open their view", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  const card = source.slice(source.indexOf("  _roomCard(room) {"), source.indexOf("  _targetText(room) {"));
  const drag = source.slice(source.indexOf("  _moveDrag(event) {"), source.indexOf("  _onPointerUp(event) {"));
  const queried = [...drag.matchAll(/querySelector\("\.([a-z-]+)"\)/g)].map((match) => match[1]);
  assert.ok(queried.includes("card-target-value"));
  for (const name of queried.filter((name) => name.startsWith("card-"))) assert.ok(card.includes(`class="${name}"`), name);
  assert.ok(source.includes("const OLD_ROUTE_SEGMENTS = { raeume: VIEW_ROOMS, pro: VIEW_PRO, zeitraffer: VIEW_TIMELAPSE };"));
  assert.ok(source.includes("OLD_ROUTE_SEGMENTS[segment] ?? VIEW_ROOMS"));
});

test("a closed card is not stretched to the height of an open one", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.ok(source.includes(".room-card:not(.is-expanded) { align-self: start; }"));
  // Open cards next to each other still stretch to the same height
  const grid = source.slice(source.indexOf(".room-grid {"), source.indexOf("}", source.indexOf(".room-grid {")));
  assert.ok(!grid.includes("align-items"));
});

test("static check of the panel file", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.ok(!source.includes("callService"), "the panel must not call services");
  assert.ok(!source.includes("activate_scene"));
  assert.ok(!source.includes("set_temperature"));
  assert.ok(!/https?:\/\//.test(source), "no external URLs");
  assert.ok(!/@import|url\(/.test(source), "no external styles or images");
  assert.ok(!/fetch\(|XMLHttpRequest|new WebSocket/.test(source), "only hass.callWS");
  assert.ok(!/NOVA|FloorCore|\bHey\b/i.test(source), "no foreign product names");
  const writes = [...source.matchAll(/controme\/panel\/[a-z_]+/g)].map((match) => match[0]);
  assert.ok(writes.every((type) => [
    "controme/panel/config", "controme/panel/set_temporary_temperature",
    "controme/panel/schedules", "controme/panel/save_schedule",
  ].includes(type)));
  assert.ok(source.includes("mode") && !/addEventListener\("wheel"/.test(source), "the mouse wheel does nothing");
});

test("static check of the preview: nothing can leave the page", () => {
  const source = readFileSync(PREVIEW_URL, "utf8");
  assert.ok(!/https?:\/\//.test(source), "no external URLs");
  assert.ok(source.includes("connect-src 'none'"));
});

test("a running raise: end, overdue and nothing without a value to return to", () => {
  const now = Date.parse("2026-11-04T12:00:00Z");
  const room = { temporaryMode: true, permanentTarget: 21, temporaryUntil: "2026-11-04T12:30:00Z" };
  assert.deepEqual(runningRaise(room, now), { end: now + 1800000, overdue: false });
  assert.deepEqual(runningRaise({ ...room, temporaryUntil: "2026-11-04T11:00:00Z" }, now), { end: now - 3600000, overdue: true });
  // A firmware that reports no mode: an end in the past is no running raise
  assert.equal(runningRaise({ ...room, temporaryMode: null, temporaryUntil: "2026-11-04T11:00:00Z" }, now), null);
  assert.equal(runningRaise({ ...room, temporaryMode: false }, now), null);
  assert.equal(runningRaise({ ...room, permanentTarget: null }, now), null);
  assert.equal(runningRaise({ ...room, temporaryUntil: null }, now), null);
  assert.equal(runningRaise({ ...room, temporaryUntil: "nonsense" }, now), null);
});

test("the countdown as hh:mm:ss, never negative", () => {
  assert.equal(formatCountdown(10799001), "03:00:00");
  assert.equal(formatCountdown(61000), "00:01:01");
  assert.equal(formatCountdown(-5000), "00:00:00");
});

test("collectRooms takes the raise of the integration, the firmware values come first", () => {
  const hass = (attributes) => ({
    entities: { "climate.a": { entity_id: "climate.a", platform: "controme", device_id: "d" } },
    devices: {},
    states: { "climate.a": { state: "heat", attributes } },
  });
  const [own] = collectRooms(hass({ raise_until: "2026-11-04T12:30:00+00:00", raise_previous_target: 21 }));
  assert.deepEqual([own.temporaryMode, own.temporaryUntil, own.permanentTarget], [true, "2026-11-04T12:30:00+00:00", 21]);
  const [firmware] = collectRooms(hass({
    temporary_mode: false, temporary_until: "x", permanent_target_temperature: 20,
    raise_until: "y", raise_previous_target: 21,
  }));
  assert.deepEqual([firmware.temporaryMode, firmware.temporaryUntil, firmware.permanentTarget], [false, "x", 20]);
});

const RAISE_CONTEXT = { allowed: true, available: true, busy: false, base: 21.5, min: 21, max: 26, duration: 30, renew: false };

test("ending or keeping a raise sends only after the confirmation", () => {
  const ask = writeReducer(WRITE_IDLE, { type: "ask", action: "reset", value: 21 }, RAISE_CONTEXT);
  assert.equal(ask.send, null);
  assert.deepEqual(ask.state, { phase: "confirm", value: 21, action: "reset" });
  const confirm = writeReducer(ask.state, { type: "confirm" }, RAISE_CONTEXT);
  assert.deepEqual(confirm.send, { action: "reset", temperature: 21 });
  assert.equal(writeReducer(ask.state, { type: "cancel" }, RAISE_CONTEXT).send, null);
  // Moving the slider afterwards is a normal raise again
  assert.equal(writeReducer(ask.state, { type: "drag", value: 22 }, RAISE_CONTEXT).state.action, undefined);
});

test("ending or keeping a raise is refused for locked rooms, without a value and while busy", () => {
  const asked = { phase: "confirm", value: 21, action: "keep" };
  assert.deepEqual(writeReducer(WRITE_IDLE, { type: "ask", action: "keep", value: 21 }, { ...RAISE_CONTEXT, allowed: false }).state, WRITE_IDLE);
  assert.deepEqual(writeReducer(WRITE_IDLE, { type: "ask", action: "reset", value: null }, RAISE_CONTEXT).state, WRITE_IDLE);
  assert.equal(writeReducer(asked, { type: "confirm" }, { ...RAISE_CONTEXT, allowed: false }).send, null);
  assert.equal(writeReducer(asked, { type: "confirm" }, { ...RAISE_CONTEXT, busy: true }).send, null);
  assert.deepEqual(writeReducer(asked, { type: "confirm" }, { ...RAISE_CONTEXT, busy: true }).state, asked);
});

test("the value of a running raise is sent again only with another duration chosen", () => {
  const same = { phase: "drag", value: 21.5 };
  assert.deepEqual(writeReducer(same, { type: "release" }, RAISE_CONTEXT).state, WRITE_IDLE);
  const renew = { ...RAISE_CONTEXT, renew: true, duration: 60 };
  const opened = writeReducer(same, { type: "release" }, renew);
  assert.equal(opened.state.phase, "confirm");
  assert.deepEqual(writeReducer(opened.state, { type: "confirm" }, renew).send, { temperature: 21.5, duration: 60 });
});

test("what a room does: an open valve heats, a falling temperature cools down", () => {
  assert.equal(roomActivity([0, 40], 21, 21), "heating");
  assert.equal(roomActivity([0, 0], 20.875, 21), "cooling");
  // One step of the sensor is no trend
  assert.equal(roomActivity([0, 0], 20.9375, 21), null);
  assert.equal(roomActivity([0], 21, 21), null);
  assert.equal(roomActivity([0], 21.1, 21), null);
  // Nothing is claimed without valve data
  assert.equal(roomActivity([], 20, 21), null);
  assert.equal(roomActivity([null], 20, 21), null);
  assert.equal(roomActivity([0], null, 21), null);
});

test("the range of the review chart in whole degrees", () => {
  assert.deepEqual(chartRange([[21.2, null, 22.4], [21]]), { min: 20, max: 23 });
  assert.deepEqual(chartRange([[null], []]), { min: SCALE_MIN, max: SCALE_MAX });
});

test("the review uses 48 hours of slots and axis labels every 12 hours", () => {
  const start = new Date(2026, 10, 2, 16, 30).getTime();
  const slots = statisticsToSlots([{ start: start + 575 * SLOT_MS, mean: 21 }, { start: start + 576 * SLOT_MS, mean: 22 }], start, REVIEW_SLOTS + 1);
  assert.equal(slots.length, REVIEW_SLOTS + 1);
  assert.equal(slots[575], 21);
  assert.equal(slots[576], null);
  assert.equal(meanPerFrame([slots], REVIEW_SLOTS + 1).length, REVIEW_SLOTS + 1);
  const ticks = axisTicks(start, () => "D", (date) => String(date.getHours()), REVIEW_SLOTS, 12);
  assert.deepEqual(ticks.map((tick) => tick.label), ["D", "12", "D", "12"]);
});

test("schedule: a week has seven days, broken data becomes an empty active week", () => {
  assert.deepEqual(emptyWeek(), [[], [], [], [], [], [], []]);
  assert.deepEqual(normalizeSchedule(null), { enabled: true, days: emptyWeek() });
  assert.deepEqual(normalizeSchedule({ enabled: false, days: [[]] }), { enabled: false, days: emptyWeek() });
  const raw = { enabled: true, days: [[{ time: "06:00", temperature: 21 }], [], [], [], [], [], []] };
  const copy = normalizeSchedule(raw);
  assert.deepEqual(copy, raw);
  copy.days[0][0].temperature = 18;
  assert.equal(raw.days[0][0].temperature, 21, "the editor never changes the data of the integration");
});

test("schedule: only valid weeks can be saved", () => {
  const week = (day) => [day, [], [], [], [], [], []];
  assert.equal(scheduleProblem(week([{ time: "06:00", temperature: 21 }, { time: "22:00", temperature: 18 }])), null);
  assert.equal(scheduleProblem(week([{ time: "", temperature: 21 }])), "time");
  assert.equal(scheduleProblem(week([{ time: "24:00", temperature: 21 }])), "time");
  assert.equal(scheduleProblem(week([{ time: "06:00", temperature: 21.3 }])), "temperature");
  assert.equal(scheduleProblem(week([{ time: "06:00", temperature: 31 }])), "temperature");
  assert.equal(scheduleProblem(week([{ time: "06:00", temperature: Number.NaN }])), "temperature");
  assert.equal(scheduleProblem(week([{ time: "06:00", temperature: 21 }, { time: "06:00", temperature: 18 }])), "duplicate");
  const many = Array.from({ length: 13 }, (_v, hour) => ({ time: `${String(hour).padStart(2, "0")}:00`, temperature: 20 }));
  assert.equal(scheduleProblem(week(many)), "count");
});

test("schedule: a new point comes an hour later on a free time, on the grid", () => {
  assert.deepEqual(newPoint([], 21.3), { time: "06:00", temperature: 21.5 });
  assert.deepEqual(newPoint([{ time: "06:00", temperature: 21 }], 19), { time: "07:00", temperature: 19 });
  assert.deepEqual(newPoint([{ time: "23:30", temperature: 21 }], null), { time: "00:00", temperature: 20 });
  const full = Array.from({ length: 24 }, (_v, hour) => ({ time: `${String(hour).padStart(2, "0")}:00`, temperature: 20 }));
  assert.equal(newPoint(full, 20), null);
});

test("schedule: copying a day fills the target days with copies", () => {
  const days = [[{ time: "06:00", temperature: 21 }], [], [], [], [], [{ time: "08:00", temperature: 20 }], []];
  const copied = copyDay(days, 0, SCHEDULE_COPY_TARGETS.workdays);
  assert.deepEqual(copied.slice(0, 5).map((day) => day.length), [1, 1, 1, 1, 1]);
  assert.deepEqual(copied[5], [{ time: "08:00", temperature: 20 }], "the weekend stays");
  copied[1][0].temperature = 18;
  assert.equal(copied[0][0].temperature, 21, "no shared objects");
  assert.deepEqual(SCHEDULE_COPY_TARGETS.all, [0, 1, 2, 3, 4, 5, 6]);
});

test("schedule: the next switching point only for an active schedule", () => {
  const room = { scheduleEnabled: true, scheduleNext: "2026-12-08T22:00:00+01:00", scheduleNextTemperature: 18 };
  assert.deepEqual(scheduleNext(room), { at: Date.parse("2026-12-08T22:00:00+01:00"), temperature: 18 });
  assert.equal(scheduleNext({ ...room, scheduleEnabled: false }), null);
  assert.equal(scheduleNext({ ...room, scheduleNext: null }), null);
  assert.equal(scheduleNext({ ...room, scheduleNextTemperature: null }), null);
});

test("schedule: rooms read the schedule attributes, a remembered value wins for the reset", () => {
  const hass = {
    entities: { "climate.a": { entity_id: "climate.a", platform: "controme", device_id: "d1" } },
    devices: { d1: { name: "A" } },
    states: {
      "climate.a": {
        state: "heat",
        attributes: {
          temperature: 22.5, raise_until: "2026-12-08T12:00:00+00:00", raise_previous_target: 21,
          schedule_enabled: true, schedule_next: "2026-12-08T22:00:00+01:00", schedule_next_temperature: 18,
          schedule_return_target: 18,
        },
      },
    },
  };
  const [room] = collectRooms(hass);
  assert.deepEqual([room.returnTarget, room.scheduleEnabled, room.hasSchedule, room.scheduleNextTemperature], [18, true, true, 18]);
  assert.equal(room.permanentTarget, 21, "what a raise starts from stays the same");
  delete hass.states["climate.a"].attributes.schedule_enabled;
  delete hass.states["climate.a"].attributes.schedule_return_target;
  const [plain] = collectRooms(hass);
  assert.deepEqual([plain.returnTarget, plain.hasSchedule, plain.scheduleEnabled], [null, false, false]);
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.ok(source.includes('action === "reset" ? room.returnTarget ?? room.permanentTarget : room.target'));
});

test("schedule: import offers other rooms with switching points, push only released rooms", () => {
  const rooms = [{ climateId: "climate.a", name: "A" }, { climateId: "climate.b", name: "B" }, { climateId: "climate.c", name: "C" }, { climateId: "climate.d", name: "D" }];
  const week = (points) => [points, [], [], [], [], [], []];
  const schedules = {
    "climate.a": { enabled: true, days: week([{ time: "06:00", temperature: 21 }]) },
    "climate.b": { enabled: false, days: week([{ time: "07:00", temperature: 20 }]) },
    "climate.c": { enabled: true, days: week([]) },
    "climate.gone": { enabled: true, days: week([{ time: "07:00", temperature: 20 }]) },
  };
  assert.deepEqual(importSources(schedules, rooms, "climate.a"), [{ entityId: "climate.b", name: "B" }], "not itself, not an empty week, not a vanished room");
  assert.deepEqual(importSources(null, rooms, "climate.a"), []);
  const allowed = new Set(["climate.a", "climate.b", "climate.d"]);
  assert.deepEqual(pushTargets(schedules, rooms, allowed, "climate.a"), [
    { entityId: "climate.b", name: "B", hasSchedule: true },
    { entityId: "climate.d", name: "D", hasSchedule: false },
  ]);
  assert.deepEqual(pushTargets(schedules, rooms, new Set(), "climate.a"), []);
});

test("schedule: an empty week is never pushed, refused rooms stay chosen with their reasons", () => {
  const filled = [[{ time: "06:00", temperature: 21 }], [], [], [], [], [], []];
  assert.equal(pushProblem(filled, 2), null);
  assert.equal(pushProblem(emptyWeek(), 0), null, "an empty week may still remove the own schedule");
  assert.equal(pushProblem(emptyWeek(), 1), "pushEmpty");
  assert.equal(pushProblem([[{ time: "", temperature: 21 }], [], [], [], [], [], []], 1), "time", "a broken week is reported first");
  const describe = (rooms) => `not pushed to: ${rooms}`;
  const failed = [
    { entityId: "climate.b", name: "B", message: "refused" },
    { entityId: "climate.c", name: "C", message: "refused" },
    { entityId: "climate.d", name: "D", message: "" },
  ];
  assert.deepEqual(pushOutcome(failed, describe), { pushTo: ["climate.b", "climate.c", "climate.d"], message: "not pushed to: B, C, D · refused" });
  assert.equal(pushOutcome([failed[2]], describe).message, "not pushed to: D", "no dangling separator");
});

test("schedule: importing only changes the editor, pushing goes through the save of each room", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  const importer = source.slice(source.indexOf("  _importSchedule()"), source.indexOf("  _onChange(event)"));
  assert.ok(importer.includes("this._editSchedule(") && !importer.includes("callWS"), "an import sends nothing");
  assert.ok(!importer.includes("enabled"), "an import leaves the active switch alone");
  const save = source.slice(source.indexOf("  async _saveSchedule()"), source.indexOf("  _scheduleDialog()"));
  assert.ok(save.indexOf("await save(schedule.entityId)") < save.indexOf("for (const target of targets)"), "the own room first");
  assert.ok(save.includes("pushProblem(schedule.days, targets.length)"), "an empty week is never pushed");
  assert.ok(save.includes("...pushOutcome(failed,"), "only refused rooms stay chosen");
  assert.equal(save.split("if (!mine()) return;").length - 1, 2, "a result never lands in another room's editor");
  const open = source.slice(source.indexOf("  async _openSchedule(entityId)"), source.indexOf("  _closeSchedule()"));
  assert.ok(open.includes('if (this._schedule?.phase === "saving") return;'), "no other editor opens during a save");
  const targets = source.slice(source.indexOf("  _pushTargets(schedule)"), source.indexOf("  async _saveSchedule()"));
  assert.ok(targets.includes("this._writeEntities") && targets.includes("schedule.pushTo.includes("));
});

test("history: the period comes from a fixed list, its slots and axis follow it", () => {
  assert.deepEqual(PERIOD_HOURS, [3, 6, 12, 24, 48, 72, 120, 168, 240]);
  assert.equal(validPeriod("48"), 48, "the stored value is a string");
  for (const broken of [null, undefined, "", "5", 0, -24, 1000, "abc"]) assert.equal(validPeriod(broken), DEFAULT_PERIOD);
  assert.equal(periodSlots(24), SLOTS, "the default is the former fixed window");
  assert.equal(periodSlots(3), 36);
  assert.equal(periodSlots(72), 864);
  assert.equal(periodSlots("nonsense"), SLOTS);
  assert.deepEqual(PERIOD_HOURS.map(periodAxisStep), [1, 1, 3, 6, 12, 12, 24, 24, 24]);
  // Up to 3 days in 5 minute steps, the long periods in hours: 10 days are 240 steps, not 2880
  assert.deepEqual(PERIOD_HOURS.map(periodSlotMs), [SLOT_MS, SLOT_MS, SLOT_MS, SLOT_MS, SLOT_MS, SLOT_MS, HOUR_MS, HOUR_MS, HOUR_MS]);
  assert.deepEqual(PERIOD_HOURS.map(periodSlots), [36, 72, 144, 288, 576, 864, 120, 168, 240]);
  assert.deepEqual([24, 72, 120, 240].map(coolingFrames), [6, 6, 1, 1], "30 minutes back, at least one step");
  const hourly = statisticsToSlots([{ start: 1000 + 2 * HOUR_MS, mean: 20 }, { start: 1000 + 240 * HOUR_MS, mean: 9 }], 1000, 241, HOUR_MS);
  assert.equal(hourly[2], 20);
  assert.equal(hourly[240], null, "the last frame stays the live state");
  // Hourly rows start on full hours, so the window of a long period ends on the last full hour
  for (const minute of [1, 59]) {
    const now = 500000 * HOUR_MS + minute * 60000;
    const long = historyWindow(now, 240);
    assert.equal(long.windowEnd, 500000 * HOUR_MS);
    assert.equal(long.windowStart, long.windowEnd - 240 * HOUR_MS);
    const rows = [{ start: long.windowStart, mean: 1 }, { start: long.windowEnd - HOUR_MS, mean: 2 }];
    const slots = statisticsToSlots(rows, long.windowStart, 241, long.slotMs);
    assert.equal(slots[0], 1, "the first hour is the first step");
    assert.equal(slots[239], 2, "the last finished hour is the step before the live state");
    const short = historyWindow(now, 24);
    assert.deepEqual([short.windowEnd, short.windowStart, short.slotMs], [now, now - 24 * HOUR_MS, SLOT_MS]);
  }
  const panelSource = readFileSync(SOURCE_URL, "utf8");
  const loadSource = panelSource.slice(panelSource.indexOf("async _loadHistory(rooms)"), panelSource.indexOf("  _renderTimelapse(floors) {"));
  assert.match(loadSource, /period: slotMs === HOUR_MS \? "hour" : "5minute"/);
  assert.match(loadSource, /slots \+ 1, slotMs\)/);
  assert.match(panelSource, /frame >= slots \? history\.loadedAt/, "the live frame shows now");
  // Every period gets some labels, never a crowded axis
  const start = new Date(2026, 11, 8, 10, 20).getTime();
  for (const hours of PERIOD_HOURS) {
    const ticks = axisTicks(start, () => "D", (date) => String(date.getHours()), periodSlots(hours), periodAxisStep(hours), periodSlotMs(hours));
    assert.ok(ticks.length >= 2 && ticks.length <= (hours > 72 ? 10 : 6), `${hours} h: ${ticks.length} labels`);
    if (hours > 72) assert.ok(ticks.every((tick) => tick.label === "D"), "days get a label at every midnight");
  }
  const source = readFileSync(SOURCE_URL, "utf8");
  const set = source.slice(source.indexOf("  _setPeriod(hours) {"), source.indexOf("  _onInput(event) {"));
  assert.ok(set.includes("this._stopPlayback();") && set.includes("this._history = null;"), "a new period loads again");
  const input = source.slice(source.indexOf("  _onInput(event) {"), source.indexOf("  _syncPeriodInput() {"));
  assert.ok(!input.includes("_setPeriod") && !input.includes("callWS"), "moving the slider loads nothing before the release");
  assert.ok(input.includes("this._periodPreview = hours;") && input.includes("this._stopPlayback();"), "the dragged period is state, not only DOM");
  const sync = source.slice(source.indexOf("  _syncPeriodInput() {"), source.indexOf("  _viewFromRoute(route) {"));
  assert.ok(sync.includes("this._shownPeriod()") && !sync.includes("activeElement"), "a render during the drag keeps the thumb");
  const view = source.slice(source.indexOf("  _renderTimelapse(floors) {"), source.indexOf("  _valveSeries(entityId) {"));
  assert.equal(view.split("texts.periods[this._shownPeriod()]").length - 1, 2, "label and aria text follow the dragged period");
  assert.ok(set.indexOf("this._periodPreview = null;") < set.indexOf("if (period === this._period)"), "the release always ends the preview");
  const timelapse = source.slice(source.indexOf("  async _loadHistory(rooms) {"), source.indexOf("  _onGlobalKey(event) {"));
  assert.ok(!/FRAMES|[^_.A-Z]SLOTS/.test(timelapse), "the history view no longer uses the fixed 24 hours");
});

test("schedule: the editor saves only with its button and stores nothing on the way", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.equal(source.split('type: "controme/panel/save_schedule"').length - 1, 1);
  const save = source.slice(source.indexOf("  async _saveSchedule()"), source.indexOf("  _scheduleDialog()"));
  assert.ok(save.includes("controme/panel/save_schedule") && save.includes("pushProblem("));
  assert.equal(source.split("_saveSchedule(").length - 1, 2, "defined once and called once");
  assert.ok(source.includes('case "schedule-save":'));
  const edit = source.slice(source.indexOf("  _editSchedule(change, notice = \"\")"), source.indexOf("  async _saveSchedule()"));
  assert.ok(!edit.includes("callWS"), "editing never sends");
  // The editor is only offered for released rooms
  const open = source.slice(source.indexOf("  async _openSchedule(entityId)"), source.indexOf("  _closeSchedule()"));
  assert.ok(open.includes("this._writeEntities.has(entityId)"));
});

test("schedule: times in the time zone of Home Assistant, not of the browser", () => {
  // Monday 7 December 2026, 23:30 UTC is already Tuesday 00:30 in Berlin
  const at = Date.parse("2026-12-07T23:30:00Z");
  assert.deepEqual(zonedParts(at, "Europe/Berlin"), { weekday: 1, date: "2026-12-08", time: "00:30" });
  assert.deepEqual(zonedParts(at, "UTC"), { weekday: 0, date: "2026-12-07", time: "23:30" });
  assert.equal(zonedParts(at, "Not/AZone").time.length, 5, "an unknown zone falls back to the browser");
});

test("schedule: after a failed load nothing can be edited or saved", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  const open = source.slice(source.indexOf("  async _openSchedule(entityId)"), source.indexOf("  _closeSchedule()"));
  assert.ok(open.includes('phase: "loadError"'));
  for (const name of ["  _editSchedule(change, notice = \"\")", "  async _saveSchedule()"]) {
    const body = source.slice(source.indexOf(name), source.indexOf("\n  }\n", source.indexOf(name)));
    assert.ok(body.includes('"loadError"'), name);
  }
  assert.ok(source.includes('const locked = ["loading", "saving", "loadError"].includes(schedule.phase);'));
});

test("fold all: floors and cards are judged separately", () => {
  const floors = [
    { key: "a", rooms: [{ key: "r1" }, { key: "r2" }] },
    { key: "b", rooms: [{ key: "r3" }] },
  ];
  const expanded = new Map();
  const isExpanded = (room) => expanded.get(room.key) ?? true;
  const all = (floorsOpen, floorsClosed, cardsOpen, cardsClosed) => ({ floorsOpen, floorsClosed, cardsOpen, cardsClosed });
  assert.deepEqual(foldState(floors, new Set(), isExpanded), all(true, false, true, false));
  expanded.set("r2", false);
  assert.deepEqual(foldState(floors, new Set(), isExpanded), all(true, false, false, false));
  assert.deepEqual(foldState(floors, new Set(["a"]), isExpanded), all(false, false, false, false));
  assert.deepEqual(foldState(floors, new Set(["a", "b"]), isExpanded), all(false, true, false, false));
  for (const key of ["r1", "r2", "r3"]) expanded.set(key, false);
  assert.deepEqual(foldState(floors, new Set(["a", "b"]), isExpanded), all(false, true, false, true));
  assert.deepEqual(foldState(floors, new Set(), isExpanded), all(true, false, false, true));
});

test("fold all: floor buttons in Übersicht and Details, card buttons only in the Übersicht", () => {
  const source = readFileSync(SOURCE_URL, "utf8");
  assert.equal(source.split("${this._foldBar(floors)}").length - 1, 2);
  assert.ok(source.includes('case "fold-all":'));
  const fold = source.slice(source.indexOf("  _foldAll(kind, open) {"), source.indexOf("  _foldBar(floors) {"));
  assert.ok(!fold.includes("callWS") && !fold.includes("_dispatchWrite"), "folding sends nothing");
  assert.ok(fold.includes("if (this._view !== VIEW_ROOMS) return;"), "cards only change in the Übersicht");
  // Floors leave the cards alone: the cards are only set in the branch for the cards
  const floorsBranch = fold.slice(fold.indexOf("} else {"));
  assert.ok(!floorsBranch.slice(0, floorsBranch.indexOf("this._render()")).includes("_expanded"));
  assert.ok(fold.indexOf("this._render()") < fold.indexOf(".focus()"), "the focus moves to the other button after the render");
  assert.ok(fold.includes('[data-kind="${kind === "cards" ? "cards" : "floors"}"][data-open="${open ? "0" : "1"}"]'), "the other button of the same pair");
  const bar = source.slice(source.indexOf("  _foldBar(floors) {"), source.indexOf("  _floorHead(floor) {"));
  assert.ok(bar.includes("this._view === VIEW_ROOMS") && bar.includes("texts.maximizeAll") && bar.includes("texts.minimizeAll"));
  // A button is off only when it would change nothing: the card buttons also open the floors
  assert.ok(bar.includes('texts.maximizeAll, "unfoldMore", state.floorsOpen && state.cardsOpen)'));
  assert.ok(bar.includes('texts.minimizeAll, "unfoldLess", state.floorsOpen && state.cardsClosed)'));
  assert.ok(bar.includes('texts.unfoldAll, "chevronDoubleDown", state.floorsOpen)'));
  assert.ok(bar.includes('texts.foldAll, "chevronDoubleUp", state.floorsClosed)'));
});

test("history: the player stays at the top while the rooms scroll", () => {
  const source = readFileSync(SOURCE_URL, "utf8").replace(/\r\n/g, "\n");
  // The player is the only child of the sticky strip, the room grid comes after it
  const page = source.slice(source.indexOf('return `<div class="page-timelapse">'), source.indexOf("  _valveSeries(entityId) {"));
  assert.ok(page.includes('<div class="tl-sticky"><div class="player">'));
  assert.ok(page.indexOf('class="tl-sticky"') < page.indexOf("${grid}"));
  const rule = source.slice(source.indexOf(".tl-sticky {"), source.indexOf(".player {"));
  assert.ok(rule.includes("position: sticky;") && rule.includes("top: -1px;"));
  // An opaque strip in the page color, above the cards and below the dialogs (z-index 10)
  assert.ok(rule.includes("background: var(--bg);"));
  assert.equal(Number(/z-index: (\d+);/.exec(rule)[1]) < 10, true);
  // The scrolling area is .main; no element between it and the strip may clip or scroll
  assert.ok(/\.main \{[^}]*overflow-y: auto;/.test(source));
  assert.ok(!/\.page-timelapse \{[^}]*overflow/.test(source));
  // A room name that gets the keyboard focus is scrolled to below the strip (the strip is 97 px high, 156 px when the player wraps)
  assert.ok(/\.tl-card-open \{[^}]*scroll-margin-top: 112px;/.test(source));
  assert.ok(/\.player \{ height: auto;[^}]*\}\n  \.tl-card-open \{ scroll-margin-top: 172px; \}/.test(source));
});

test("hidden rooms: left out of every view, a floor without visible rooms goes with them", () => {
  const room = (id, floorId) => ({ climateId: `climate.r${id}`, key: `climate.r${id}`, name: `R${id}`, roomId: id, floorId, floorIndex: floorId, floorName: `F${floorId}` });
  const rooms = [room(1, 1), room(2, 1), room(3, 2)];
  // Nothing hidden (or no answer of the integration yet): every room, the same list
  assert.equal(visibleRooms(rooms, new Set()), rooms);
  assert.equal(visibleRooms(rooms, undefined), rooms);
  const visible = visibleRooms(rooms, new Set(["climate.r2", "climate.r3", "climate.unknown"]));
  assert.deepEqual(visible.map((entry) => entry.climateId), ["climate.r1"]);
  assert.deepEqual(groupFloors(visible).map((floor) => floor.key), ["1"]);
  assert.deepEqual(groupFloors(visibleRooms(rooms, new Set(["climate.r1"]))).map((floor) => [floor.key, floor.rooms.length]), [["1", 1], ["2", 1]]);

  const source = readFileSync(SOURCE_URL, "utf8");
  // Every view and every lookup of the panel goes through the filtered list
  assert.equal(source.split("visibleRooms(collectRooms(this._hass)").length - 1, 1);
  assert.equal(source.split("collectRooms(this._hass)").length - 1, 2, "the second one only tells hidden from missing rooms");
  // No room is drawn before the answer of the integration, hidden rooms would flash up
  assert.ok(source.includes("if (!this._configLoaded) return"));
  assert.ok(source.includes("return visibleRooms(collectRooms(this._hass), this._hiddenEntities);"));
  assert.ok(source.includes("hidden = Array.isArray(answer?.hidden_entities) ? answer.hidden_entities : [];"));
  // Hiding is no permission: the allowlist is read and checked as before
  assert.ok(source.includes("this._writeEntities.has(room.climateId)"));
});
