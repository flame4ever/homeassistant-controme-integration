// Controme dashboard panel: a single file, no dependencies, no external requests.
// Icon paths are from Material Design Icons (Apache License 2.0).
// The panel only reads Home Assistant states; it writes only with the WebSocket commands
// controme/panel/set_temporary_temperature, reset_temporary_temperature and
// keep_temporary_temperature, which the integration checks against the allowlist of the
// config entry.

const STORAGE_PERIOD = "controme-panel-period";
// The logo lies next to this file, so no request leaves Home Assistant
const LOGO_URL = new URL("logo.png", import.meta.url).href;
const VIEW_ROOMS = "rooms";
const VIEW_PRO = "pro";
const VIEW_TIMELAPSE = "timelapse";
const VIEW_ROOM = "room";
const ROUTE_SEGMENTS = { [VIEW_ROOMS]: "uebersicht", [VIEW_PRO]: "details", [VIEW_TIMELAPSE]: "verlauf", [VIEW_ROOM]: "raum" };
const OLD_ROUTE_SEGMENTS = { raeume: VIEW_ROOMS, pro: VIEW_PRO, zeitraffer: VIEW_TIMELAPSE };
const DEFAULT_PREFIX = "/controme-dashboard";
const CONFIG_PATH = "/config/integrations/integration/controme";
// Home Assistant opens the default dashboard of the user for the root path
const HOME_PATH = "/";

// Temperature scale of the bars in °C
export const SCALE_MIN = 15;
export const SCALE_MAX = 30;
// Boost: from the current target up to this many Kelvin higher, never above 30 °C
export const RAISE_MAX_KELVIN = 5;
export const ABSOLUTE_MAX_TEMP = 30;
export const TEMP_STEP = 0.5;
export const DURATIONS = [30, 60, 120, 180];
export const DEFAULT_DURATION = 120;
export const PENDING_TIMEOUT_MS = 30000;
// Time-lapse: 24 hours of 5 minute statistics plus the live state as the last frame
export const SLOT_MS = 5 * 60 * 1000;
export const SLOTS = 288;
export const FRAMES = SLOTS + 1;
// The history view can show these many hours instead. Up to 3 days it uses the 5 minute statistics,
// above that the hourly ones: Home Assistant keeps the short ones only about 10 days, and 10 days
// of them would be some hundred thousand rows
export const PERIOD_HOURS = [3, 6, 12, 24, 48, 72, 120, 168, 240];
export const HOUR_MS = 60 * 60 * 1000;
const SHORT_STATISTICS_HOURS = 72;
export const DEFAULT_PERIOD = 24;
// Review of one room: 48 hours of the same statistics
export const REVIEW_SLOTS = 576;
// A room without an open valve counts as cooling down if it lost this much in 30 minutes
export const COOLING_KELVIN = 0.1;
const COOLING_MS = 30 * 60 * 1000;
const PLAY_DURATION_MS = 30000;
const HISTORY_MAX_AGE_MS = 5 * 60 * 1000;

const isNumber = (value) => typeof value === "number" && Number.isFinite(value);

/** Convert a Home Assistant value to a number, null if it is none. */
export function toNumber(value) {
  if (isNumber(value)) return value;
  if (typeof value !== "string" || value.trim() === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/** Position of a temperature on the 15-30 °C scale in percent, clamped; null without a value. */
export function scalePercent(temperature) {
  if (!isNumber(temperature)) return null;
  const percent = ((temperature - SCALE_MIN) / (SCALE_MAX - SCALE_MIN)) * 100;
  return Math.min(100, Math.max(0, percent));
}

/** Effective target = target - total offset (2 decimals), null if one of them is missing. */
export function effectiveTarget(target, offset) {
  if (!isNumber(target) || !isNumber(offset)) return null;
  return Math.round((target - offset) * 100) / 100;
}

/**
 * What a raise starts from: the permanent target if the firmware reports one, so a running
 * raise cannot be stacked; otherwise, and while no temporary value runs, the current target.
 */
export function raiseBase(target, permanent, temporaryMode) {
  return isNumber(permanent) && temporaryMode !== false ? permanent : target;
}

/**
 * The value after a temporary raise, null unless the firmware reports a running raise with
 * a permanent target and an end in the future; nothing is estimated.
 */
export function afterTemporary(permanent, until, temporaryMode, now) {
  if (temporaryMode === false || !isNumber(permanent) || typeof until !== "string") return null;
  const end = Date.parse(until);
  if (!Number.isFinite(end) || end <= now) return null;
  return { temperature: permanent, end };
}

/**
 * A running raise of a room: its end, and if that has passed while Controme still reports the
 * value (the duration is only approximate). Null without a known end and value to return to.
 */
export function runningRaise(room, now) {
  if (room.temporaryMode === false || !isNumber(room.permanentTarget) || typeof room.temporaryUntil !== "string") return null;
  const end = Date.parse(room.temporaryUntil);
  if (!Number.isFinite(end) || (end <= now && room.temporaryMode !== true)) return null;
  return { end, overdue: end <= now };
}

/** The remaining time as hh:mm:ss. */
export function formatCountdown(milliseconds) {
  const seconds = Math.max(0, Math.ceil(milliseconds / 1000));
  const pad = (value) => String(value).padStart(2, "0");
  return `${pad(Math.floor(seconds / 3600))}:${pad(Math.floor(seconds / 60) % 60)}:${pad(seconds % 60)}`;
}

/** The range of the boost slider from what a raise starts from, null without a value. */
export function sliderRange(target, maxTemp = ABSOLUTE_MAX_TEMP) {
  if (!isNumber(target)) return null;
  const limit = Math.min(isNumber(maxTemp) ? maxTemp : ABSOLUTE_MAX_TEMP, ABSOLUTE_MAX_TEMP);
  return { min: target, max: Math.max(target, Math.min(target + RAISE_MAX_KELVIN, limit)) };
}

/** Round to steps of 0.5 and clamp into min..max, staying on a step inside the range. */
export function clampToStep(value, min, max) {
  const low = Math.ceil(min / TEMP_STEP) * TEMP_STEP;
  const high = Math.floor(max / TEMP_STEP) * TEMP_STEP;
  const rounded = Math.round(value / TEMP_STEP) * TEMP_STEP;
  if (high < low) return min;
  return Math.min(high, Math.max(low, rounded));
}

/** Position of a value in a range from 0 to 1. */
export function ratioFromValue(value, range) {
  if (!range || range.max <= range.min) return 0;
  return Math.min(1, Math.max(0, (value - range.min) / (range.max - range.min)));
}

/** The slider value for a pointer position from 0 to 1: a value on the grid, or the current target. */
export function valueFromRatio(ratio, range) {
  const bounded = Math.min(1, Math.max(0, ratio));
  const raw = range.min + bounded * (range.max - range.min);
  const onGrid = clampToStep(raw, range.min, range.max);
  return Math.abs(raw - range.min) < Math.abs(raw - onGrid) ? range.min : onGrid;
}

/** The next grid value for an arrow key; below the grid it goes back to the current target. */
export function steppedValue(current, delta, min, max) {
  const position = current / TEMP_STEP;
  const nearest = Math.round(position);
  const onGrid = Math.abs(position - nearest) < 1e-9;
  const step = delta > 0
    ? (onGrid ? nearest + 1 : Math.ceil(position))
    : (onGrid ? nearest - 1 : Math.floor(position));
  const next = step * TEMP_STEP;
  if (next < min) return min;
  const high = Math.floor(max / TEMP_STEP) * TEMP_STEP;
  return next > high ? Math.max(current, high) : next;
}

/** Whether every floor is open or closed, and whether every card is, for the buttons that change all of them. */
export function foldState(floors, closedFloors, isExpanded) {
  const rooms = floors.flatMap((floor) => floor.rooms);
  return {
    floorsOpen: floors.every((floor) => !closedFloors.has(floor.key)),
    floorsClosed: floors.every((floor) => closedFloors.has(floor.key)),
    cardsOpen: rooms.every((room) => isExpanded(room)),
    cardsClosed: rooms.every((room) => !isExpanded(room)),
  };
}

// A press without this much movement is a click and changes nothing
export const DRAG_THRESHOLD_PX = 3;

/** The slider value while dragging: where the handle started plus the pointer movement. */
export function dragValue(startRatio, deltaX, usableWidth, range) {
  return valueFromRatio(startRatio + deltaX / usableWidth, range);
}

/** The text of an error of the integration in the language of the user, from its translations. */
export function errorText(err, localize) {
  const translate = (domain, key, placeholders) =>
    (typeof localize === "function" && localize(`component.${domain}.exceptions.${key}.message`, placeholders)) || "";
  if (err?.translation_domain && err?.translation_key) {
    const text = translate(err.translation_domain, err.translation_key, err.translation_placeholders ?? undefined);
    if (text) return text;
  }
  if (err?.code === "unauthorized") {
    const text = translate("controme", "panel_unauthorized");
    if (text) return text;
  }
  return typeof err?.message === "string" ? err.message : "";
}

export const WRITE_IDLE = Object.freeze({ phase: "idle" });

/**
 * State machine of the write UI of one room. Only the event "confirm" in the phase
 * "confirm" can return something to send. Releasing the slider, the keyboard, timeouts
 * or new states never send anything. "ask" opens the same confirmation for ending or
 * keeping a running raise, it carries the action and the value this leads to.
 *
 * context: { allowed, available, busy, base, min, max, duration, renew }
 * renew: the value of a running raise may be sent again, with another duration.
 * Returns { state, send }; send is { temperature, duration }, { action, temperature } or null.
 */
export function writeReducer(state, event, context) {
  const keep = { state, send: null };
  const { phase } = state;
  const editable = phase === "idle" || phase === "drag" || phase === "confirm" || phase === "error";
  switch (event.type) {
    case "drag":
      if (!editable || !context.allowed || !context.available) return keep;
      return { state: { phase: "drag", value: event.value }, send: null };
    case "step": {
      if (!editable || !context.allowed || !context.available) return keep;
      // A raise that is already above the range starts from the end of the range
      const current = isNumber(state.value) ? state.value : Math.min(context.max, Math.max(context.min, context.base));
      const value = steppedValue(current, event.delta, context.min, context.max);
      return { state: { phase: "drag", value }, send: null };
    }
    case "release":
      if (phase !== "drag") return keep;
      if (state.value === context.base && !context.renew) return { state: WRITE_IDLE, send: null };
      return { state: { phase: "confirm", value: state.value }, send: null };
    case "ask":
      if (!editable || !context.allowed || !context.available || !isNumber(event.value)) return keep;
      return { state: { phase: "confirm", value: event.value, action: event.action }, send: null };
    case "cancel":
      return editable ? { state: WRITE_IDLE, send: null } : keep;
    case "confirm": {
      if (phase !== "confirm") return keep;
      if (state.action) {
        if (!context.allowed || !context.available || context.busy) return { state: context.busy ? state : WRITE_IDLE, send: null };
        return { state: { phase: "sending", value: state.value }, send: { action: state.action, temperature: state.value } };
      }
      const valid =
        context.allowed &&
        context.available &&
        !context.busy &&
        (state.value !== context.base || context.renew) &&
        state.value >= context.min &&
        state.value <= context.max &&
        DURATIONS.includes(context.duration);
      if (!valid) return { state: context.busy ? state : WRITE_IDLE, send: null };
      return {
        state: { phase: "sending", value: state.value },
        send: { temperature: state.value, duration: context.duration },
      };
    }
    case "sent":
      return phase === "sending" ? { state: { phase: "pending", value: state.value }, send: null } : keep;
    case "failed":
      return phase === "sending" ? { state: { phase: "error", message: event.message }, send: null } : keep;
    case "target":
      return phase === "pending" && event.value === state.value ? { state: WRITE_IDLE, send: null } : keep;
    case "timeout":
      return phase === "pending" ? { state: WRITE_IDLE, send: null } : keep;
    default:
      return keep;
  }
}

/** Put statistic rows { start, mean } into the slots of the window, gaps stay null. */
export function statisticsToSlots(rows, windowStart, length = FRAMES, slotMs = SLOT_MS) {
  const slots = new Array(length).fill(null);
  for (const row of Array.isArray(rows) ? rows : []) {
    const start = typeof row.start === "string" ? Date.parse(row.start) : row.start;
    const index = Math.floor((start - windowStart) / slotMs);
    if (index >= 0 && index < length - 1 && isNumber(row.mean)) slots[index] = row.mean;
  }
  return slots;
}

/** A period of the history view in hours: one of PERIOD_HOURS, anything else is the default. */
export function validPeriod(hours) {
  const value = Number(hours);
  return PERIOD_HOURS.includes(value) ? value : DEFAULT_PERIOD;
}

/** How long one step of a period is: 5 minutes, or an hour for the long periods. */
export function periodSlotMs(hours) {
  return validPeriod(hours) > SHORT_STATISTICS_HOURS ? HOUR_MS : SLOT_MS;
}

/** The steps of a period. */
export function periodSlots(hours) {
  return (validPeriod(hours) * HOUR_MS) / periodSlotMs(hours);
}

/**
 * The window of a period that ends at `now`. The hourly statistics start on full hours, so the
 * window of a long period ends on the last full hour: every step is then exactly one of their rows.
 */
export function historyWindow(now, hours) {
  const slotMs = periodSlotMs(hours);
  const windowEnd = slotMs === HOUR_MS ? Math.floor(now / HOUR_MS) * HOUR_MS : now;
  return { slotMs, windowEnd, windowStart: windowEnd - periodSlots(hours) * slotMs };
}

/** How many steps back a room is compared with to see it cool down: 30 minutes, at least one step. */
export function coolingFrames(hours) {
  return Math.max(1, Math.round(COOLING_MS / periodSlotMs(hours)));
}

/** Every how many hours the axis of a period gets a label, so about four to six fit. */
export function periodAxisStep(hours) {
  const period = validPeriod(hours);
  if (period <= 6) return 1;
  if (period <= 12) return 3;
  if (period <= 24) return 6;
  // Days: a label at every midnight
  return period <= 72 ? 12 : 24;
}

/** The mean of the given values per frame, null where none of them has a value. */
export function meanPerFrame(seriesList, length = FRAMES) {
  const result = new Array(length).fill(null);
  for (let frame = 0; frame < length; frame += 1) {
    let sum = 0;
    let count = 0;
    for (const series of seriesList) {
      const value = series[frame];
      if (isNumber(value)) {
        sum += value;
        count += 1;
      }
    }
    if (count) result[frame] = sum / count;
  }
  return result;
}

/** SVG paths of the house area on a canvas one unit wide per value and 100 high: gaps stay open, nothing is interpolated. */
export function areaPaths(values) {
  const clampPercent = (value) => Math.min(100, Math.max(0, value));
  const fills = [];
  const lines = [];
  let segment = [];
  const flush = () => {
    if (segment.length > 1) {
      const points = segment.map(([x, y]) => `${x} ${y.toFixed(1)}`).join("L");
      lines.push(`M${points}`);
      fills.push(`M${segment[0][0]} 100L${points}L${segment[segment.length - 1][0]} 100Z`);
    }
    segment = [];
  };
  values.forEach((value, index) => {
    if (isNumber(value)) segment.push([index, 100 - clampPercent(value)]);
    else flush();
  });
  flush();
  return { fill: fills.join(""), line: lines.join("") };
}

/** What a room does at a moment: an open valve heats, else a falling temperature cools down. */
export function roomActivity(valves, current, earlier) {
  const known = valves.filter(isNumber);
  if (!known.length) return null;
  if (known.some((value) => value > 0)) return "heating";
  return isNumber(current) && isNumber(earlier) && earlier - current >= COOLING_KELVIN ? "cooling" : null;
}

/** The whole degrees around the values of the series, the bar scale without any value. */
export function chartRange(seriesList) {
  const values = seriesList.flat().filter(isNumber);
  if (!values.length) return { min: SCALE_MIN, max: SCALE_MAX };
  return { min: Math.floor(Math.min(...values) - 0.5), max: Math.ceil(Math.max(...values) + 0.5) };
}

/** Axis labels of the window in local time, a new day shows its weekday. */
export function axisTicks(windowStart, formatDay, formatHour, slots = SLOTS, everyHours = 6, slotMs = SLOT_MS) {
  const ticks = [];
  const first = new Date(windowStart);
  first.setMinutes(0, 0, 0);
  const hours = Math.ceil((slots * slotMs) / 3600000) + 1;
  for (let hour = 0; hour <= hours; hour += 1) {
    const time = new Date(first.getTime() + hour * 3600000);
    if (time.getTime() <= windowStart || time.getTime() >= windowStart + slots * slotMs) continue;
    if (time.getHours() % everyHours !== 0) continue;
    ticks.push({
      percent: ((time.getTime() - windowStart) / (slots * slotMs)) * 100,
      label: time.getHours() === 0 ? formatDay(time) : formatHour(time),
    });
  }
  return ticks;
}

// Weekly schedule: seven days, Monday first, at most this many switching points a day
export const SCHEDULE_DAYS = 7;
export const SCHEDULE_MAX_POINTS = 12;
export const SCHEDULE_MIN_TEMP = 5;
export const SCHEDULE_MAX_TEMP = 30;
const TIME_PATTERN = /^([01]\d|2[0-3]):([0-5]\d)$/;
// Indexes of the days the copy buttons fill
export const SCHEDULE_COPY_TARGETS = { workdays: [0, 1, 2, 3, 4], weekend: [5, 6], all: [0, 1, 2, 3, 4, 5, 6] };

/** A week without switching points. */
export function emptyWeek() {
  return Array.from({ length: SCHEDULE_DAYS }, () => []);
}

/** A copy of a schedule from the integration, a missing or broken one is an empty, active week. */
export function normalizeSchedule(raw) {
  const days = Array.isArray(raw?.days) && raw.days.length === SCHEDULE_DAYS
    ? raw.days.map((day) => (Array.isArray(day) ? day.map((point) => ({ time: String(point?.time ?? ""), temperature: Number(point?.temperature) })) : []))
    : emptyWeek();
  return { enabled: raw ? raw.enabled !== false : true, days };
}

/** Why a week cannot be saved: "time", "temperature", "duplicate" or "count"; null if it can. */
export function scheduleProblem(days) {
  for (const day of days) {
    if (day.length > SCHEDULE_MAX_POINTS) return "count";
    const times = new Set();
    for (const point of day) {
      if (!TIME_PATTERN.test(point.time)) return "time";
      const temperature = point.temperature;
      if (!isNumber(temperature) || temperature < SCHEDULE_MIN_TEMP || temperature > SCHEDULE_MAX_TEMP || (temperature / TEMP_STEP) % 1) {
        return "temperature";
      }
      if (times.has(point.time)) return "duplicate";
      times.add(point.time);
    }
  }
  return null;
}

/** A new switching point for a day: an hour after the last one, or the first free full hour. */
export function newPoint(day, temperature) {
  const taken = new Set(day.map((point) => point.time));
  const pad = (value) => String(value).padStart(2, "0");
  const last = day.length ? Number(day[day.length - 1].time.slice(0, 2)) : 5;
  const start = Number.isInteger(last) ? last + 1 : 6;
  for (let offset = 0; offset < 24; offset += 1) {
    const time = `${pad((start + offset) % 24)}:00`;
    if (!taken.has(time)) {
      const value = isNumber(temperature) ? clampToStep(temperature, SCHEDULE_MIN_TEMP, SCHEDULE_MAX_TEMP) : 20;
      return { time, temperature: value };
    }
  }
  return null;
}

/** The week with the points of one day copied to the target days (copies, not shared objects). */
export function copyDay(days, from, targets) {
  return days.map((day, index) => (index !== from && targets.includes(index) ? days[from].map((point) => ({ ...point })) : day));
}

/** Rooms whose stored week can be imported: other rooms with at least one switching point. */
export function importSources(schedules, rooms, ownId) {
  return rooms
    .filter((room) => room.climateId !== ownId && normalizeSchedule(schedules?.[room.climateId]).days.some((day) => day.length))
    .map((room) => ({ entityId: room.climateId, name: room.name }));
}

/** Rooms a week can be pushed to: other rooms the panel may write to. */
export function pushTargets(schedules, rooms, writeEntities, ownId) {
  return rooms
    .filter((room) => room.climateId !== ownId && writeEntities.has(room.climateId))
    .map((room) => ({ entityId: room.climateId, name: room.name, hasSchedule: Object.hasOwn(schedules ?? {}, room.climateId) }));
}

/** Why a week cannot be saved for this many other rooms too; an empty week would remove their schedules. */
export function pushProblem(days, targetCount) {
  return scheduleProblem(days) ?? (targetCount > 0 && !days.some((day) => day.length) ? "pushEmpty" : null);
}

/** After a push with refused rooms: only those stay chosen, and the text names them with their reasons. */
export function pushOutcome(failed, describe) {
  const reasons = [...new Set(failed.map((target) => target.message).filter(Boolean))];
  return {
    pushTo: failed.map((target) => target.entityId),
    message: [describe(failed.map((target) => target.name).join(", ")), ...reasons].join(" · "),
  };
}

/** The name of an entity of a room without the room in front, whichever of its names Home Assistant used. */
export function withoutRoomPrefix(friendly, room) {
  const text = String(friendly ?? "");
  for (const prefix of [room.haName, room.name]) {
    if (prefix && text.startsWith(`${prefix} `)) return text.slice(prefix.length + 1);
  }
  return text;
}

/** The next switching point reported by the integration, null without an active schedule. */
export function scheduleNext(room) {
  if (!room.scheduleEnabled || typeof room.scheduleNext !== "string" || !isNumber(room.scheduleNextTemperature)) return null;
  const at = Date.parse(room.scheduleNext);
  return Number.isFinite(at) ? { at, temperature: room.scheduleNextTemperature } : null;
}

/**
 * Weekday (0 = Monday), date and time of a moment in the time zone of Home Assistant, which
 * the schedule uses; the browser may be in another time zone. Falls back to the browser's.
 */
export function zonedParts(at, timeZone) {
  const options = { weekday: "short", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  let format;
  try {
    format = new Intl.DateTimeFormat("en-US", { ...options, timeZone: timeZone || undefined });
  } catch (_err) {
    format = new Intl.DateTimeFormat("en-US", options);
  }
  const parts = Object.fromEntries(format.formatToParts(new Date(at)).map((part) => [part.type, part.value]));
  const weekday = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(parts.weekday);
  const hour = parts.hour === "24" ? "00" : parts.hour;
  return { weekday, date: `${parts.year}-${parts.month}-${parts.day}`, time: `${hour}:${parts.minute}` };
}

const UNUSABLE = new Set(["unavailable", "unknown"]);

/** The number of an entity state, null if it is unavailable or none. */
export function stateNumber(hass, entityId) {
  const stateObj = entityId ? hass.states[entityId] : undefined;
  if (!stateObj || UNUSABLE.has(stateObj.state)) return null;
  return toNumber(stateObj.state);
}

/**
 * The rooms of the integration from the entity registry, never from entity names:
 * platform "controme", grouped by device, the role comes from translation_key.
 */
export function collectRooms(hass) {
  const entries = Object.values(hass.entities ?? {}).filter((entry) => entry.platform === "controme");
  const rooms = new Map();
  for (const entry of entries) {
    if (!entry.entity_id.startsWith("climate.")) continue;
    const stateObj = hass.states[entry.entity_id];
    const device = entry.device_id ? hass.devices?.[entry.device_id] : undefined;
    const attributes = stateObj?.attributes ?? {};
    // What the integration remembers about its own raise, if the firmware reports nothing
    const raiseUntil = typeof attributes.raise_until === "string" ? attributes.raise_until : null;
    const raisePrevious = toNumber(attributes.raise_previous_target);
    rooms.set(entry.device_id ?? entry.entity_id, {
      key: entry.entity_id,
      climateId: entry.entity_id,
      // The name Controme reports (the integration gives it to the device), not a rename in Home Assistant
      name: device?.name ?? attributes.friendly_name ?? entry.entity_id,
      // What Home Assistant puts in front of the names of the room's entities
      haName: device?.name_by_user ?? device?.name ?? null,
      attributes,
      available: Boolean(stateObj) && !UNUSABLE.has(stateObj.state),
      current: toNumber(attributes.current_temperature),
      target: toNumber(attributes.temperature),
      temporaryMode: typeof attributes.temporary_mode === "boolean" ? attributes.temporary_mode : raiseUntil ? true : null,
      temporaryUntil: attributes.temporary_until ?? raiseUntil,
      permanentTarget: toNumber(attributes.permanent_target_temperature) ?? raisePrevious,
      // A switching point that came during a temporary value, the value a reset returns to
      returnTarget: toNumber(attributes.schedule_return_target),
      scheduleEnabled: attributes.schedule_enabled === true,
      hasSchedule: typeof attributes.schedule_enabled === "boolean",
      scheduleNext: typeof attributes.schedule_next === "string" ? attributes.schedule_next : null,
      scheduleNextTemperature: toNumber(attributes.schedule_next_temperature),
      maxTemp: toNumber(attributes.max_temp),
      floorId: attributes.floor_id ?? null,
      floorIndex: toNumber(attributes.floor_index),
      floorName: typeof attributes.floor_name === "string" ? attributes.floor_name : "",
      roomId: attributes.room_id ?? null,
      icon: attributes.room_icon ?? null,
      outputs: attributes.outputs && typeof attributes.outputs === "object" ? attributes.outputs : null,
      sensors: {},
      returns: [],
      outputSensors: [],
    });
  }
  for (const entry of entries) {
    const room = rooms.get(entry.device_id);
    if (!room || entry.entity_id.startsWith("climate.")) continue;
    if (entry.translation_key === "return") room.returns.push(entry.entity_id);
    else if (entry.translation_key === "output") room.outputSensors.push(entry.entity_id);
    else if (entry.translation_key) room.sensors[entry.translation_key] = entry.entity_id;
  }
  return [...rooms.values()].map((room) => {
    room.returns.sort(naturalCompare);
    room.outputSensors.sort(naturalCompare);
    return room;
  });
}

/** The rooms the panel shows: without the ones hidden in the options of the integration. */
export function visibleRooms(rooms, hidden) {
  if (!hidden || !hidden.size) return rooms;
  return rooms.filter((room) => !hidden.has(room.climateId));
}

const naturalCompare = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });

/** Group rooms by floor in the order of /temps/, the rooms of a floor by their ID. */
export function groupFloors(rooms) {
  const floors = new Map();
  for (const room of rooms) {
    const key = String(room.floorId);
    if (!floors.has(key)) {
      floors.set(key, { key, name: room.floorName, index: room.floorIndex, rooms: [] });
    }
    floors.get(key).rooms.push(room);
  }
  const position = (floor) => (floor.index === null ? Number.MAX_SAFE_INTEGER : floor.index);
  const sorted = [...floors.values()].sort((a, b) => position(a) - position(b));
  for (const floor of sorted) {
    floor.rooms.sort((a, b) => naturalCompare(a.roomId ?? a.name, b.roomId ?? b.name));
  }
  return sorted;
}

/** True if the user hid the sidebar of Home Assistant, then only the menu button opens it. */
export function sidebarHidden(hass) {
  return hass?.dockedSidebar === "always_hidden";
}

const TEXTS = {
  de: {
    title: "Heizung",
    rooms: "Übersicht",
    pro: "Details",
    timelapse: "Verlauf",
    config: "Konfiguration",
    menu: "Menü",
    home: "Home Assistant",
    loading: "Daten werden geladen …",
    noRooms: "Keine Controme-Räume gefunden.",
    allHidden: "Alle Räume sind in den Optionen der Integration ausgeblendet.",
    current: "Aktuell",
    target: "Ziel",
    expand: "Karte aufklappen",
    collapse: "Karte einklappen",
    expandAll: "Alle Karten auf- oder zuklappen",
    unfoldAll: "Alle aufklappen",
    foldAll: "Alle einklappen",
    maximizeAll: "Alle maximieren",
    minimizeAll: "Alle minimieren",
    foldBar: "Etagen und Karten",
    foldFloors: "Etagen",
    foldCards: "Karten",
    toggleFloor: "Etage ein- oder ausblenden",
    unavailable: "Nicht verfügbar",
    unavailableHint: "Controme meldet für diesen Raum gerade keine Daten.",
    floorFallback: "Räume",
    timelapseSubtitle: (count) => `Was im Haus passiert ist, zum Abspielen · ${count} Räume`,
    period: "Zeitraum",
    periods: { 3: "3 Stunden", 6: "6 Stunden", 12: "12 Stunden", 24: "24 Stunden", 48: "2 Tage", 72: "3 Tage", 120: "5 Tage", 168: "7 Tage", 240: "10 Tage" },
    periodHourly: "Ab 5 Tagen in Stundenschritten.",
    legendActual: "Ist-Temperatur",
    legendTarget: "Soll",
    legendValvesOutput: "Ventilöffnung je Heizkreis",
    legendValvesRoom: "Ventilöffnung je Raum",
    play: "Abspielen",
    pause: "Pause",
    position: "Zeitpunkt",
    valvesHint: "Ventilsensoren in HA aktivieren, die Historie beginnt ab dann.",
    historyMissing: "Der Verlauf ist nicht verfügbar (Recorder nicht aktiv oder keine Antwort). Die Karten zeigen die aktuellen Werte.",
    historyLoading: "Verlauf wird geladen …",
    soll: "Soll",
    offset: "Offset",
    effective: "Effektives Ziel (Soll − Offset)",
    actual: "Ist",
    deviation: "Regelabweichung",
    output: "Ausgang",
    returnFlow: "Rücklauf",
    raise: "Boost",
    after: "Danach:",
    afterAt: (temperature, time) => `${temperature} um ${time}`,
    afterAtDay: (temperature, day, time) => `${temperature} ${day} um ${time}`,
    readOnly: "Nur Anzeige",
    readOnlyHint: "Dieser Raum ist im Panel nicht freigegeben.",
    duration: "Dauer",
    durations: { 30: "30 min", 60: "1 h", 120: "2 h", 180: "3 h" },
    confirmQuestion: (room, temperature, duration) => `${room} auf ${temperature} für ${duration}?`,
    confirm: "Bestätigen",
    cancel: "Abbrechen",
    pending: "wird übernommen",
    pendingHint: "Controme meldet den Wert nach einigen Sekunden.",
    writeFailed: "Nicht übernommen",
    maxReached: "Die Höchsttemperatur ist erreicht.",
    raiseLeft: "noch ca.",
    raiseOverdue: "Geplantes Ende vorbei, Controme meldet den Wert noch.",
    raiseRunning: "Boost läuft",
    raiseReset: "Boost beenden",
    raiseEdit: "Dauer ändern",
    raiseKeep: "Dauerhaft übernehmen",
    confirmReset: (room, temperature) => `${room} zurück auf ${temperature}?`,
    confirmKeep: (room, temperature) => `${room} dauerhaft auf ${temperature}?`,
    reviewTitle: "Rückblick",
    reviewSubtitle: "Die letzten 48 Stunden dieses Raums",
    reviewOpen: "Rückblick öffnen",
    reviewBack: "Details",
    roomMissing: "Diesen Raum gibt es nicht mehr.",
    valve: "Ventil",
    legendHeating: "Ventil offen",
    legendCooling: "Kühlt ab",
    schedule: "Zeitprogramm",
    scheduleOpen: "Zeitprogramm bearbeiten",
    scheduleTitle: (room) => `Zeitprogramm · ${room}`,
    scheduleNext: (temperature, time) => `${temperature} ab ${time}`,
    scheduleNextDay: (temperature, day, time) => `${temperature} ab ${day} ${time}`,
    scheduleOff: "Aus",
    schedulePaused: "Pausiert, der Raum ist im Panel nicht freigegeben.",
    scheduleActive: "Zeitprogramm aktiv",
    scheduleEmptyDay: "Keine Schaltzeiten an diesem Tag.",
    scheduleAdd: "Schaltzeit hinzufügen",
    scheduleRemove: "Schaltzeit entfernen",
    scheduleTime: "Uhrzeit",
    scheduleTemperature: "Temperatur",
    scheduleCopy: "Diesen Tag übernehmen für",
    scheduleCopyTargets: { workdays: "Mo–Fr", weekend: "Sa–So", all: "Alle Tage" },
    scheduleSave: "Speichern",
    scheduleClose: "Schließen",
    scheduleLoading: "Zeitprogramm wird geladen …",
    scheduleSaving: "wird gespeichert",
    scheduleSaveFailed: "Nicht gespeichert",
    scheduleLoadFailed: "Das Zeitprogramm konnte nicht geladen werden, daher lässt es sich gerade nicht bearbeiten.",
    scheduleDays: "Wochentag",
    scheduleProblems: {
      time: "Jede Schaltzeit braucht eine Uhrzeit.",
      temperature: "Temperaturen von 5 bis 30 °C in Schritten von 0,5.",
      duplicate: "Eine Uhrzeit darf pro Tag nur einmal vorkommen.",
      count: "Höchstens 12 Schaltzeiten pro Tag.",
      pushEmpty: "Ein leeres Zeitprogramm lässt sich nicht übertragen.",
    },
    scheduleImport: "Schaltzeiten aus anderem Raum übernehmen",
    scheduleImportChoose: "Raum wählen …",
    scheduleImportApply: "Übernehmen",
    scheduleImportHint: "Ersetzt alle Schaltzeiten in diesem Dialog. Gespeichert wird erst mit „Speichern“.",
    schedulePush: "Beim Speichern auch übertragen auf",
    schedulePushReplaces: "ersetzt das vorhandene Zeitprogramm",
    scheduleSavePush: (count) => `Speichern für ${count} Räume`,
    scheduleImported: (room) => `Schaltzeiten aus ${room} übernommen, noch nicht gespeichert.`,
    schedulePushFailed: (rooms) => `Hier gespeichert, aber nicht übertragen auf: ${rooms}`,
    scheduleHint: "Zu jeder Schaltzeit wird die Solltemperatur dauerhaft gesetzt. Läuft gerade ein Boost, gilt der neue Wert danach. Schaltzeiten während eines Neustarts von Home Assistant werden nicht nachgeholt. Ein Zeitprogramm in Controme für diesen Raum bitte abschalten.",
  },
  en: {
    title: "Heating",
    rooms: "Overview",
    pro: "Details",
    timelapse: "History",
    config: "Configuration",
    menu: "Menu",
    home: "Home Assistant",
    loading: "Loading data …",
    noRooms: "No Controme rooms found.",
    allHidden: "All rooms are hidden in the options of the integration.",
    current: "Current",
    target: "Target",
    expand: "Expand card",
    collapse: "Collapse card",
    expandAll: "Expand or collapse all cards",
    unfoldAll: "Expand all",
    foldAll: "Collapse all",
    maximizeAll: "Maximize all",
    minimizeAll: "Minimize all",
    foldBar: "Floors and cards",
    foldFloors: "Floors",
    foldCards: "Cards",
    toggleFloor: "Show or hide floor",
    unavailable: "Unavailable",
    unavailableHint: "Controme currently reports no data for this room.",
    floorFallback: "Rooms",
    timelapseSubtitle: (count) => `What happened in the house, to play back · ${count} rooms`,
    period: "Period",
    periods: { 3: "3 hours", 6: "6 hours", 12: "12 hours", 24: "24 hours", 48: "2 days", 72: "3 days", 120: "5 days", 168: "7 days", 240: "10 days" },
    periodHourly: "From 5 days on in steps of an hour.",
    legendActual: "Current temperature",
    legendTarget: "Target",
    legendValvesOutput: "Valve opening per circuit",
    legendValvesRoom: "Valve opening per room",
    play: "Play",
    pause: "Pause",
    position: "Point in time",
    valvesHint: "Enable the valve sensors in HA, the history starts from then on.",
    historyMissing: "The history is not available (recorder not active or no answer). The cards show the current values.",
    historyLoading: "Loading history …",
    soll: "Target",
    offset: "Offset",
    effective: "Effective target (target − offset)",
    actual: "Current",
    deviation: "Control deviation",
    output: "Output",
    returnFlow: "Return",
    raise: "Boost",
    after: "Then:",
    afterAt: (temperature, time) => `${temperature} at ${time}`,
    afterAtDay: (temperature, day, time) => `${temperature} ${day} at ${time}`,
    readOnly: "Read only",
    readOnlyHint: "This room is not released for the panel.",
    duration: "Duration",
    durations: { 30: "30 min", 60: "1 h", 120: "2 h", 180: "3 h" },
    confirmQuestion: (room, temperature, duration) => `${room} to ${temperature} for ${duration}?`,
    confirm: "Confirm",
    cancel: "Cancel",
    pending: "being applied",
    pendingHint: "Controme reports the value after a few seconds.",
    writeFailed: "Not applied",
    maxReached: "The maximum temperature is reached.",
    raiseLeft: "about",
    raiseOverdue: "The planned end has passed, Controme still reports the value.",
    raiseRunning: "Boost is running",
    raiseReset: "End boost",
    raiseEdit: "Change duration",
    raiseKeep: "Keep permanently",
    confirmReset: (room, temperature) => `${room} back to ${temperature}?`,
    confirmKeep: (room, temperature) => `${room} permanently to ${temperature}?`,
    reviewTitle: "Review",
    reviewSubtitle: "The last 48 hours of this room",
    reviewOpen: "Open review",
    reviewBack: "Details",
    roomMissing: "This room no longer exists.",
    valve: "Valve",
    legendHeating: "Valve open",
    legendCooling: "Cooling down",
    schedule: "Schedule",
    scheduleOpen: "Edit schedule",
    scheduleTitle: (room) => `Schedule · ${room}`,
    scheduleNext: (temperature, time) => `${temperature} from ${time}`,
    scheduleNextDay: (temperature, day, time) => `${temperature} from ${day} ${time}`,
    scheduleOff: "Off",
    schedulePaused: "Paused, the room is not released for the panel.",
    scheduleActive: "Schedule active",
    scheduleEmptyDay: "No switching points on this day.",
    scheduleAdd: "Add switching point",
    scheduleRemove: "Remove switching point",
    scheduleTime: "Time",
    scheduleTemperature: "Temperature",
    scheduleCopy: "Use this day for",
    scheduleCopyTargets: { workdays: "Mon–Fri", weekend: "Sat–Sun", all: "All days" },
    scheduleSave: "Save",
    scheduleClose: "Close",
    scheduleLoading: "Loading schedule …",
    scheduleSaving: "saving",
    scheduleSaveFailed: "Not saved",
    scheduleLoadFailed: "The schedule could not be loaded, so it cannot be edited right now.",
    scheduleDays: "Day of the week",
    scheduleProblems: {
      time: "Every switching point needs a time.",
      temperature: "Temperatures from 5 to 30 °C in steps of 0.5.",
      duplicate: "A time may appear only once per day.",
      count: "At most 12 switching points per day.",
      pushEmpty: "An empty schedule cannot be pushed.",
    },
    scheduleImport: "Take switching points from another room",
    scheduleImportChoose: "Choose a room …",
    scheduleImportApply: "Import",
    scheduleImportHint: "Replaces all switching points in this dialog. Nothing is stored before \"Save\".",
    schedulePush: "On saving, also push to",
    schedulePushReplaces: "replaces the existing schedule",
    scheduleSavePush: (count) => `Save for ${count} rooms`,
    scheduleImported: (room) => `Switching points taken from ${room}, not saved yet.`,
    schedulePushFailed: (rooms) => `Saved here, but not pushed to: ${rooms}`,
    scheduleHint: "At every switching point the target temperature is set permanently. While a boost runs, the new value applies afterwards. Switching points during a restart of Home Assistant are not caught up. Please switch off a schedule in Controme for this room.",
  },
};

const ICON_PATHS = {
  grid: "M3 11H11V3H3M5 5H9V9H5M13 21H21V13H13M15 15H19V19H15M3 21H11V13H3M5 15H9V19H5M13 3V11H21V3M19 9H15V5H19Z",
  list: "M7,5H21V7H7V5M7,13V11H21V13H7M4,4.5A1.5,1.5 0 0,1 5.5,6A1.5,1.5 0 0,1 4,7.5A1.5,1.5 0 0,1 2.5,6A1.5,1.5 0 0,1 4,4.5M4,10.5A1.5,1.5 0 0,1 5.5,12A1.5,1.5 0 0,1 4,13.5A1.5,1.5 0 0,1 2.5,12A1.5,1.5 0 0,1 4,10.5M7,19V17H21V19H7M4,16.5A1.5,1.5 0 0,1 5.5,18A1.5,1.5 0 0,1 4,19.5A1.5,1.5 0 0,1 2.5,18A1.5,1.5 0 0,1 4,16.5Z",
  history: "M13.5,8H12V13L16.28,15.54L17,14.33L13.5,12.25V8M13,3A9,9 0 0,0 4,12H1L4.96,16.03L9,12H6A7,7 0 0,1 13,5A7,7 0 0,1 20,12A7,7 0 0,1 13,19C11.07,19 9.32,18.21 8.06,16.94L6.64,18.36C8.27,20 10.5,21 13,21A9,9 0 0,0 22,12A9,9 0 0,0 13,3",
  chevronDown: "M7.41,8.58L12,13.17L16.59,8.58L18,10L12,16L6,10L7.41,8.58Z",
  chevronUp: "M7.41,15.41L12,10.83L16.59,15.41L18,14L12,8L6,14L7.41,15.41Z",
  unfoldMore: "M12,18.17L8.83,15L7.41,16.41L12,21L16.59,16.41L15.17,15M12,5.83L15.17,9L16.58,7.59L12,3L7.41,7.59L8.83,9L12,5.83Z",
  unfoldLess: "M16.59,5.41L15.17,4L12,7.17L8.83,4L7.41,5.41L12,10M7.41,18.59L8.83,20L12,16.83L15.17,20L16.58,18.59L12,14L7.41,18.59Z",
  chevronDoubleUp: "M7.41,18.41L6,17L12,11L18,17L16.59,18.41L12,13.83L7.41,18.41M7.41,12.41L6,11L12,5L18,11L16.59,12.41L12,7.83L7.41,12.41Z",
  chevronDoubleDown: "M16.59,5.59L18,7L12,13L6,7L7.41,5.59L12,10.17L16.59,5.59M16.59,11.59L18,13L12,19L6,13L7.41,11.59L12,16.17L16.59,11.59Z",
  cog: "M12,8A4,4 0 0,1 16,12A4,4 0 0,1 12,16A4,4 0 0,1 8,12A4,4 0 0,1 12,8M12,10A2,2 0 0,0 10,12A2,2 0 0,0 12,14A2,2 0 0,0 14,12A2,2 0 0,0 12,10M10,22C9.75,22 9.54,21.82 9.5,21.58L9.13,18.93C8.5,18.68 7.96,18.34 7.44,17.94L4.95,18.95C4.73,19.03 4.46,18.95 4.34,18.73L2.34,15.27C2.21,15.05 2.27,14.78 2.46,14.63L4.57,12.97L4.5,12L4.57,11L2.46,9.37C2.27,9.22 2.21,8.95 2.34,8.73L4.34,5.27C4.46,5.05 4.73,4.96 4.95,5.05L7.44,6.05C7.96,5.66 8.5,5.32 9.13,5.07L9.5,2.42C9.54,2.18 9.75,2 10,2H14C14.25,2 14.46,2.18 14.5,2.42L14.87,5.07C15.5,5.32 16.04,5.66 16.56,6.05L19.05,5.05C19.27,4.96 19.54,5.05 19.66,5.27L21.66,8.73C21.79,8.95 21.73,9.22 21.54,9.37L19.43,11L19.5,12L19.43,13L21.54,14.63C21.73,14.78 21.79,15.05 21.66,15.27L19.66,18.73C19.54,18.95 19.27,19.04 19.05,18.95L16.56,17.95C16.04,18.34 15.5,18.68 14.87,18.93L14.5,21.58C14.46,21.82 14.25,22 14,22H10M11.25,4L10.88,6.61C9.68,6.86 8.62,7.5 7.85,8.39L5.44,7.35L4.69,8.65L6.8,10.2C6.4,11.37 6.4,12.64 6.8,13.8L4.68,15.36L5.43,16.66L7.86,15.62C8.63,16.5 9.68,17.14 10.87,17.38L11.24,20H12.76L13.13,17.39C14.32,17.14 15.37,16.5 16.14,15.62L18.57,16.66L19.32,15.36L17.2,13.81C17.6,12.64 17.6,11.37 17.2,10.2L19.31,8.65L18.56,7.35L16.15,8.39C15.38,7.5 14.32,6.86 13.12,6.62L12.75,4H11.25Z",
  menu: "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z",
  homeAssistant: "M21.8,13H20V21H13V17.67L15.79,14.88L16.5,15C17.66,15 18.6,14.06 18.6,12.9C18.6,11.74 17.66,10.8 16.5,10.8A2.1,2.1 0 0,0 14.4,12.9L14.5,13.61L13,15.13V9.65C13.66,9.29 14.1,8.6 14.1,7.8A2.1,2.1 0 0,0 12,5.7A2.1,2.1 0 0,0 9.9,7.8C9.9,8.6 10.34,9.29 11,9.65V15.13L9.5,13.61L9.6,12.9A2.1,2.1 0 0,0 7.5,10.8A2.1,2.1 0 0,0 5.4,12.9A2.1,2.1 0 0,0 7.5,15L8.21,14.88L11,17.67V21H4V13H2.25C1.83,13 1.42,13 1.42,12.79C1.43,12.57 1.85,12.15 2.28,11.72L11,3C11.33,2.67 11.67,2.33 12,2.33C12.33,2.33 12.67,2.67 13,3L17,7V6H19V9L21.78,11.78C22.18,12.18 22.59,12.59 22.6,12.8C22.6,13 22.2,13 21.8,13M7.5,12A0.9,0.9 0 0,1 8.4,12.9A0.9,0.9 0 0,1 7.5,13.8A0.9,0.9 0 0,1 6.6,12.9A0.9,0.9 0 0,1 7.5,12M16.5,12C17,12 17.4,12.4 17.4,12.9C17.4,13.4 17,13.8 16.5,13.8A0.9,0.9 0 0,1 15.6,12.9A0.9,0.9 0 0,1 16.5,12M12,6.9C12.5,6.9 12.9,7.3 12.9,7.8C12.9,8.3 12.5,8.7 12,8.7C11.5,8.7 11.1,8.3 11.1,7.8C11.1,7.3 11.5,6.9 12,6.9Z",
  lock: "M12,17C10.89,17 10,16.1 10,15C10,13.89 10.89,13 12,13A2,2 0 0,1 14,15A2,2 0 0,1 12,17M18,20V10H6V20H18M18,8A2,2 0 0,1 20,10V20A2,2 0 0,1 18,22H6C4.89,22 4,21.1 4,20V10C4,8.89 4.89,8 6,8H7V6A5,5 0 0,1 12,1A5,5 0 0,1 17,6V8H18M12,3A3,3 0 0,0 9,6V8H15V6A3,3 0 0,0 12,3Z",
  close: "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z",
  pencil: "M20.71,7.04C21.1,6.65 21.1,6 20.71,5.63L18.37,3.29C18,2.9 17.35,2.9 16.96,3.29L15.12,5.12L18.87,8.87M3,17.25V21H6.75L17.81,9.93L14.06,6.18L3,17.25Z",
  play: "M8,5.14V19.14L19,12.14L8,5.14Z",
  pause: "M14,19H18V5H14M6,19H10V5H6V19Z",
  sofa: "M12.5 7C12.5 5.89 13.39 5 14.5 5H18C19.1 5 20 5.9 20 7V9.16C18.84 9.57 18 10.67 18 11.97V14H12.5V7M6 11.96V14H11.5V7C11.5 5.89 10.61 5 9.5 5H6C4.9 5 4 5.9 4 7V9.15C5.16 9.56 6 10.67 6 11.96M20.66 10.03C19.68 10.19 19 11.12 19 12.12V15H5V12C5 10.9 4.11 10 3 10S1 10.9 1 12V17C1 18.1 1.9 19 3 19V21H5V19H19V21H21V19C22.1 19 23 18.1 23 17V12C23 10.79 21.91 9.82 20.66 10.03Z",
  bed: "M19,7H11V14H3V5H1V20H3V17H21V20H23V11A4,4 0 0,0 19,7M7,13A3,3 0 0,0 10,10A3,3 0 0,0 7,7A3,3 0 0,0 4,10A3,3 0 0,0 7,13Z",
  shower: "M21,14V15C21,16.91 19.93,18.57 18.35,19.41L19,22H17L16.5,20C16.33,20 16.17,20 16,20H8C7.83,20 7.67,20 7.5,20L7,22H5L5.65,19.41C4.07,18.57 3,16.91 3,15V14H2V12H20V5A1,1 0 0,0 19,4C18.5,4 18.12,4.34 18,4.79C18.63,5.33 19,6.13 19,7H13A3,3 0 0,1 16,4C16.06,4 16.11,4 16.17,4C16.58,2.84 17.69,2 19,2A3,3 0 0,1 22,5V14H21V14M19,14H5V15A3,3 0 0,0 8,18H16A3,3 0 0,0 19,15V14Z",
  toilet: "M9,22H17V19.5C19.41,17.87 21,15.12 21,12V4A2,2 0 0,0 19,2H15C13.89,2 13,2.9 13,4V12H3C3,15.09 5,18 9,19.5V22M5.29,14H18.71C18.14,15.91 16.77,17.5 15,18.33V20H11V18.33C9,18 5.86,15.91 5.29,14M15,4H19V12H15V4M16,5V8H18V5H16Z",
  stairs: "M15,5V9H11V13H7V17H3V20H10V16H14V12H18V8H22V5H15Z",
  desk: "M3 6H21C21.55 6 22 6.45 22 7C22 7.55 21.55 8 21 8V19H19V17H15V19H13V8H5V19H3V8C2.45 8 2 7.55 2 7C2 6.45 2.45 6 3 6M16 10.5V11H18V10.5C18 10.22 17.78 10 17.5 10H16.5C16.22 10 16 10.22 16 10.5M16 14.5V15H18V14.5C18 14.22 17.78 14 17.5 14H16.5C16.22 14 16 14.22 16 14.5Z",
  shoe: "M2 15C2 15 2 12 4 12C4.68 12 5.46 11.95 6.28 11.82C7.2 12.54 8.5 13 10 13H10.25L8.56 11.29C8.91 11.18 9.25 11.05 9.59 10.91L11.5 12.82C11.89 12.74 12.25 12.63 12.58 12.5L10.55 10.45C10.85 10.28 11.14 10.11 11.43 9.91L13.5 12C13.8 11.79 14.04 11.56 14.25 11.32L12.22 9.29C12.46 9.07 12.7 8.83 12.92 8.58L14.79 10.45C14.91 10.14 15 9.83 15 9.5C15 8.65 14.55 7.89 13.84 7.28C13.89 7.19 13.95 7.1 14 7L15.53 6.23C16.38 7.17 18.14 7.84 20.25 7.97L20.3 8H21C21 8 22 9 22 12.5C22 13.07 22 13.57 21.96 14H19C17.9 14 16.58 14.26 15.3 14.5C14.12 14.76 12.9 15 12 15H2M21 17C21 17 21.58 17 21.86 15H19C17 15 14 16 12 16H2.28C2.62 16.6 3.26 17 4 17H21Z",
  brick: "M19 6V5A2 2 0 0 0 17 3H15A2 2 0 0 0 13 5V6H11V5A2 2 0 0 0 9 3H7A2 2 0 0 0 5 5V6H3V20H21V6Z",
  dots: "M16,12A2,2 0 0,1 18,10A2,2 0 0,1 20,12A2,2 0 0,1 18,14A2,2 0 0,1 16,12M10,12A2,2 0 0,1 12,10A2,2 0 0,1 14,12A2,2 0 0,1 12,14A2,2 0 0,1 10,12M4,12A2,2 0 0,1 6,10A2,2 0 0,1 8,12A2,2 0 0,1 6,14A2,2 0 0,1 4,12Z",
  clock: "M12,20A8,8 0 0,0 20,12A8,8 0 0,0 12,4A8,8 0 0,0 4,12A8,8 0 0,0 12,20M12,2A10,10 0 0,1 22,12A10,10 0 0,1 12,22C6.47,22 2,17.5 2,12A10,10 0 0,1 12,2M12.5,7V12.25L17,14.92L16.25,16.15L11,13V7H12.5Z",
  plus: "M19,13H13V19H11V13H5V11H11V5H13V11H19V13Z",
  delete: "M19,4H15.5L14.5,3H9.5L8.5,4H5V6H19M6,19A2,2 0 0,0 8,21H16A2,2 0 0,0 18,19V7H6V19Z",
  homeThermometer: "M19 8C20.11 8 21 8.9 21 10V16.76C21.61 17.31 22 18.11 22 19C22 20.66 20.66 22 19 22C17.34 22 16 20.66 16 19C16 18.11 16.39 17.31 17 16.76V10C17 8.9 17.9 8 19 8M19 9C18.45 9 18 9.45 18 10V11H20V10C20 9.45 19.55 9 19 9M5 20V12H2L12 3L16.4 6.96C15.54 7.69 15 8.78 15 10V16C14.37 16.83 14 17.87 14 19L14.1 20H5Z",
};

// Icon names of the Controme room list, unknown names get the default icon
export const ROOM_ICONS = {
  sofa: "sofa",
  bett: "bed",
  dusche: "shower",
  toilette: "toilet",
  stufen: "stairs",
  desk: "desk",
  schuhe: "shoe",
  spiel: "brick",
  punkte: "dots",
};
const ROOM_ICON_COLORS = {
  sofa: "#c8102e",
  bed: "#8fcbd6",
  shower: "#2f9bd6",
  toilet: "#8a82c9",
  stairs: "#7d8285",
  desk: "#e0a12b",
  shoe: "#9a6fd0",
  brick: "#f0a92e",
  dots: "#8a8e91",
  homeThermometer: "#5b7fd6",
};

const roomIconTile = (room) => {
  const name = ROOM_ICONS[room.icon] ?? "homeThermometer";
  return `<span class="tile" style="color:${ROOM_ICON_COLORS[name]}">${icon(name)}</span>`;
};

/** Bars use the decimal separator of the language, the number columns always a point. */
const formatComma = (value, digits, language) => {
  const text = value.toFixed(digits);
  return String(language ?? "").toLowerCase().startsWith("de") ? text.replace(".", ",") : text;
};

const degrees = (value, digits = 1) => (isNumber(value) ? `${value.toFixed(digits)}°` : "");

const icon = (name) =>
  `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="${ICON_PATHS[name]}"></path></svg>`;

const escapeHtml = (value) =>
  String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);

/** Bring an element in line with new HTML, so focus, hover and transitions survive updates. */
function morph(target, source) {
  const sourceAttributes = source.attributes;
  for (const attribute of [...target.attributes]) {
    if (!source.hasAttribute(attribute.name)) target.removeAttribute(attribute.name);
  }
  for (const attribute of sourceAttributes) {
    if (target.getAttribute(attribute.name) !== attribute.value) {
      target.setAttribute(attribute.name, attribute.value);
    }
  }
  const targetChildren = [...target.childNodes];
  const sourceChildren = [...source.childNodes];
  sourceChildren.forEach((child, index) => {
    const current = targetChildren[index];
    if (!current) {
      target.appendChild(child.cloneNode(true));
    } else if (current.nodeType !== child.nodeType || current.nodeName !== child.nodeName) {
      target.replaceChild(child.cloneNode(true), current);
    } else if (child.nodeType === 1) {
      morph(current, child);
    } else if (current.nodeValue !== child.nodeValue) {
      current.nodeValue = child.nodeValue;
    }
  });
  for (let index = targetChildren.length - 1; index >= sourceChildren.length; index -= 1) {
    target.removeChild(targetChildren[index]);
  }
}

const BASE_CSS = `
:host {
  display: block;
  height: 100%;
  --bg: var(--primary-background-color, #f4f5f7);
  --surface: var(--card-background-color, #ffffff);
  --line: var(--divider-color, #dfe2e6);
  --line-soft: color-mix(in srgb, var(--line) 60%, transparent);
  --text: var(--primary-text-color, #1c1f23);
  --text-2: var(--secondary-text-color, #5f6670);
  --text-3: color-mix(in srgb, var(--text-2) 75%, transparent);
  --nav: var(--text);
  --accent: var(--primary-color, #3d6fd8);
  --nav-active-bg: color-mix(in srgb, var(--accent) 14%, transparent);
  --accent-dark: color-mix(in srgb, var(--accent) 68%, black);
  --accent-text: color-mix(in srgb, var(--accent) 58%, var(--text));
  --on-accent: #ffffff;
  --heat: var(--state-climate-heat-color, #f57c00);
  --toggle-bg: color-mix(in srgb, var(--text) 7%, transparent);
  --track: color-mix(in srgb, var(--text) 12%, transparent);
  --track-line: color-mix(in srgb, var(--text) 20%, transparent);
  --fill: var(--accent);
  --bar: color-mix(in srgb, var(--text) 40%, transparent);
  --bar-line: color-mix(in srgb, var(--text) 12%, transparent);
  --band: color-mix(in srgb, var(--accent) 22%, transparent);
  --soll: var(--text);
  --handle: #ffffff;
  --shadow: rgba(26, 30, 31, 0.14);
  --danger: var(--error-color, #b3261e);
  --tint-heat: color-mix(in srgb, var(--heat) 16%, var(--surface));
  --tint-cool: color-mix(in srgb, var(--accent) 12%, var(--surface));
  color-scheme: light;
}
:host([dark]) {
  --bg: var(--primary-background-color, #111318);
  --surface: var(--card-background-color, #1c1f26);
  --line: var(--divider-color, #2d323b);
  --line-soft: color-mix(in srgb, var(--line) 60%, transparent);
  --text: var(--primary-text-color, #e6e9ee);
  --text-2: var(--secondary-text-color, #a3aab5);
  --text-3: color-mix(in srgb, var(--text-2) 75%, transparent);
  --nav: var(--text);
  --accent: var(--primary-color, #7aa2f7);
  --nav-active-bg: color-mix(in srgb, var(--accent) 14%, transparent);
  --accent-dark: color-mix(in srgb, var(--accent) 68%, black);
  --accent-text: color-mix(in srgb, var(--accent) 78%, var(--text));
  --on-accent: #ffffff;
  --heat: var(--state-climate-heat-color, #ff9d3b);
  --toggle-bg: color-mix(in srgb, var(--text) 7%, transparent);
  --track: color-mix(in srgb, var(--text) 12%, transparent);
  --track-line: color-mix(in srgb, var(--text) 20%, transparent);
  --fill: var(--accent);
  --bar: color-mix(in srgb, var(--text) 40%, transparent);
  --bar-line: color-mix(in srgb, var(--text) 12%, transparent);
  --band: color-mix(in srgb, var(--accent) 22%, transparent);
  --soll: var(--text);
  --handle: #e9edef;
  --shadow: rgba(0, 0, 0, 0.45);
  --danger: var(--error-color, #f2877f);
  --tint-heat: color-mix(in srgb, var(--heat) 16%, var(--surface));
  --tint-cool: color-mix(in srgb, var(--accent) 12%, var(--surface));
  color-scheme: dark;
}
* { box-sizing: border-box; }
svg { display: block; width: 100%; height: 100%; fill: currentColor; }
button { font: inherit; color: inherit; background: none; border: 0; padding: 0; cursor: pointer; }
a { color: inherit; text-decoration: none; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.app {
  position: relative;
  display: flex;
  /* ha-panel-custom pads itself by the safe area and sets no height of its own */
  height: calc(100vh - var(--safe-area-inset-top, 0px) - var(--safe-area-inset-bottom, 0px));
  height: calc(100dvh - var(--safe-area-inset-top, 0px) - var(--safe-area-inset-bottom, 0px));
  background: var(--bg);
  color: var(--text);
  font-family: var(--ha-font-family-body, Roboto, "Segoe UI", system-ui, sans-serif);
  font-size: 14px;
  line-height: 1.3;
  overflow: hidden;
  -webkit-font-smoothing: antialiased;
}
.column { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; }
.topbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 0 8px;
  min-height: 56px;
  padding: 0 12px 0 20px;
  background: var(--surface);
  border-bottom: 1px solid var(--line);
}
.menu-button { display: none; flex: 0 0 44px; width: 44px; height: 44px; padding: 10px; color: var(--text-2); }
.topbar-logo { flex: 0 0 auto; width: auto; height: 24px; margin-right: 12px; }
.spacer { flex: 1 1 auto; }
.tabs { display: flex; flex: 0 0 auto; align-self: stretch; gap: 4px; margin-left: 16px; }
.tab {
  min-height: 56px;
  padding: 0 14px;
  border-top: 2px solid transparent;
  border-bottom: 2px solid transparent;
  color: var(--text-2);
  font-weight: 500;
}
.tab:hover { color: var(--text); }
.tab[aria-current="page"] { color: var(--accent-text); border-bottom-color: var(--accent); }
.top-link { flex: 0 0 40px; width: 40px; height: 40px; padding: 9px; border-radius: 50%; color: var(--text-2); }
.top-link:hover { background: var(--toggle-bg); }
.main { flex: 1 1 auto; min-height: 0; overflow-y: auto; container-type: inline-size; }
.empty { padding: 48px 24px; text-align: center; color: var(--text-2); }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }

/* Below 768 px, or when Home Assistant reports a narrow layout: the views move to their own row */
@media (max-width: 767px) {
  .menu-button { display: block; }
  .topbar { flex-wrap: wrap; padding: 0 8px 0 4px; }
  .tabs { order: 9; flex: 1 0 100%; margin: 0; overflow-x: auto; overflow-y: hidden; border-top: 1px solid var(--line); }
  .tab { flex: 1 0 auto; min-height: 44px; }
  .top-home { display: none; }
}
:host([narrow]) .menu-button { display: block; }
:host([narrow]) .topbar { flex-wrap: wrap; padding: 0 8px 0 4px; }
:host([narrow]) .tabs { order: 9; flex: 1 0 100%; margin: 0; overflow-x: auto; overflow-y: hidden; border-top: 1px solid var(--line); }
:host([narrow]) .tab { flex: 1 0 auto; min-height: 44px; }
/* The menu button already leads to Home Assistant there */
:host([narrow]) .top-home { display: none; }
:host([sidebar-hidden]) .top-home { display: block; }
/* A hidden Home Assistant sidebar is only reachable through the menu button */
:host([sidebar-hidden]) .menu-button { display: block; }
:host([sidebar-hidden]) .topbar { padding-left: 4px; }
`;

const ROOMS_CSS = `
.page-rooms { max-width: 1400px; margin: 0 auto; padding: 16px 20px 40px; }
.floor + .floor { margin-top: 28px; }
.floor-head { display: flex; align-items: center; min-height: 40px; }
.floor-title {
  display: flex;
  align-items: center;
  gap: 4px;
  height: 32px;
  font-size: 15px;
  font-weight: 500;
  color: var(--text-2);
}
.floor-title svg { width: 16px; height: 16px; color: var(--text-3); transition: transform 0.15s; }
.floor-title[aria-expanded="false"] svg { transform: rotate(-90deg); }
.floor-action { width: 32px; height: 32px; padding: 7px; color: var(--text-2); border-radius: 50%; }
.floor-action:hover { background: var(--toggle-bg); }
.fold-bar { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 4px 16px; margin-bottom: 8px; }
.fold-group { display: flex; gap: 4px; }
.fold-button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 32px;
  padding: 0 12px 0 8px;
  border-radius: 16px;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  color: var(--text-2);
}
.fold-button svg { width: 18px; height: 18px; }
.fold-button:hover:not(:disabled) { background: var(--toggle-bg); }
.fold-button:disabled { opacity: 0.4; cursor: default; }
.room-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 12px;
  margin-top: 8px;
}
.room-card {
  position: relative;
  padding: 14px 8px 14px 16px;
  border: 1px solid var(--line);
  border-radius: var(--ha-card-border-radius, 12px);
  background: var(--surface);
}
.room-card.is-expanded { padding-bottom: 18px; }
/* A closed card keeps its own height next to an open one, open cards in a row stay equal */
.room-card:not(.is-expanded) { align-self: start; }
.room-card.is-unavailable { border-style: dashed; }
.room-card.is-unavailable .card-current { color: var(--text-3); }
.card-head { display: flex; align-items: center; gap: 12px; min-height: 44px; }
.tile {
  flex: 0 0 40px;
  width: 40px;
  height: 40px;
  padding: 9px;
  border-radius: 50%;
  background: color-mix(in srgb, currentColor 16%, transparent);
}
.card-title { flex: 1 1 auto; min-width: 0; }
.card-name { display: block; font-size: 16px; font-weight: 500; color: var(--text); overflow-wrap: anywhere; }
.card-target { display: block; margin-top: 2px; font-size: 13px; color: var(--text-2); }
.card-current { flex: 0 0 auto; font-size: 28px; font-weight: 400; line-height: 32px; color: var(--text); font-variant-numeric: tabular-nums; }
.card-toggle { position: relative; flex: 0 0 40px; width: 40px; height: 40px; padding: 9px; color: var(--text-2); border-radius: 50%; }
.card-toggle:hover { background: var(--toggle-bg); }
.card-body { padding-right: 8px; }
.card-note { margin-top: 16px; text-align: center; color: var(--text-2); }
.card-note strong { display: block; color: var(--text); font-size: 14px; font-weight: 500; line-height: 18px; }
.card-note span { display: block; margin-top: 4px; font-size: 13px; line-height: 18px; }
.slider-label { display: flex; justify-content: space-between; margin-top: 16px; font-size: 13px; color: var(--text-2); }
.slider { position: relative; height: 26px; margin-top: 12px; border-radius: 13px; }
.slider-track {
  position: absolute;
  inset: 10px 0 auto;
  height: 6px;
  border: 1px solid var(--track-line);
  border-radius: 3px;
  background: var(--track);
  overflow: hidden;
}
.slider-fill { height: 100%; background: var(--fill); }
/* The touch area of the handle is 44 px, the visible handle 26 px */
.slider-handle {
  position: absolute;
  top: -9px;
  width: 44px;
  height: 44px;
  margin-left: -9px;
  touch-action: none;
  cursor: grab;
}
.slider-handle:focus { outline: none; }
.slider-handle:focus-visible::before { outline: 2px solid var(--accent); outline-offset: 2px; }
.slider-handle::before {
  content: "";
  position: absolute;
  inset: 9px;
  border: 1px solid var(--track-line);
  border-radius: 50%;
  background: var(--handle);
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.18);
}
.slider.is-dragging .slider-handle { cursor: grabbing; }
.slider.is-locked .slider-handle { cursor: not-allowed; touch-action: auto; }
.slider.is-locked .slider-handle::before { background: color-mix(in srgb, var(--text) 12%, var(--surface)); box-shadow: none; }
.slider.is-locked .slider-fill { opacity: 0.55; }
.card-note .note-lock { display: inline-block; width: 14px; height: 14px; margin: 0 4px -2px 0; }
.note-error strong { color: var(--danger); }
.note-pending strong { color: var(--accent-text); }
.duration { margin-top: 16px; text-align: center; }
.duration-label { font-size: 13px; line-height: 18px; color: var(--text-2); }
.duration-options { display: flex; justify-content: center; gap: 6px; margin-top: 6px; }
.duration-options button {
  min-width: 52px;
  height: 28px;
  padding: 0 8px;
  border: 1px solid var(--line);
  border-radius: 14px;
  color: var(--text-2);
  font-size: 13px;
}
.duration-options button[aria-pressed="true"] {
  border-color: var(--accent);
  background: var(--nav-active-bg);
  color: var(--accent-text);
  font-weight: 600;
}
.confirm { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line-soft); text-align: center; }
.confirm-text { font-size: 14px; color: var(--text); overflow-wrap: anywhere; }
.confirm-actions { display: flex; justify-content: center; gap: 8px; margin-top: 10px; }
.confirm-actions button {
  min-height: 36px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 600;
}
.confirm-yes { background: var(--accent-dark); color: var(--on-accent); }
.confirm-no { border: 1px solid var(--line); color: var(--text-2); }
.is-editing { color: var(--accent-text); }
.schedule-row { display: flex; align-items: center; gap: 8px; margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line-soft); color: var(--text-2); font-size: 13px; }
.schedule-row .schedule-icon { flex: 0 0 18px; width: 18px; height: 18px; color: var(--text-3); }
.schedule-text { flex: 1 1 auto; min-width: 0; }
.schedule-text strong { color: var(--text); font-weight: 600; }
.schedule-open {
  flex: 0 0 auto;
  min-height: 32px;
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: 16px;
  color: var(--accent-text);
  font-size: 13px;
  font-weight: 600;
}
.schedule-open:hover { background: var(--nav-active-bg); }
.dialog-backdrop {
  position: fixed;
  inset: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  background: rgba(0, 0, 0, 0.4);
}
.dialog {
  display: flex;
  flex-direction: column;
  width: min(560px, 100%);
  max-height: 100%;
  border-radius: 14px;
  background: var(--surface);
  box-shadow: 0 12px 32px var(--shadow);
  overflow: hidden;
}
.dialog-head { display: flex; align-items: center; gap: 8px; padding: 14px 10px 14px 20px; border-bottom: 1px solid var(--line); }
.dialog-title { flex: 1 1 auto; min-width: 0; font-size: 17px; font-weight: 600; color: var(--nav); overflow-wrap: anywhere; }
.dialog-close { flex: 0 0 44px; width: 44px; height: 44px; padding: 11px; color: var(--text-2); border-radius: 8px; }
.dialog-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding: 16px 20px; }
.dialog-foot { display: flex; justify-content: flex-end; gap: 8px; padding: 12px 20px; border-top: 1px solid var(--line); }
.dialog-foot button { min-height: 40px; padding: 0 18px; border-radius: 8px; font-weight: 600; }
.schedule-enabled { display: flex; align-items: center; gap: 10px; min-height: 44px; font-weight: 600; cursor: pointer; }
.schedule-enabled input { width: 20px; height: 20px; accent-color: var(--accent-dark); }
.day-tabs { display: flex; gap: 4px; margin-top: 10px; }
.day-tabs button {
  flex: 1 1 0;
  min-width: 0;
  min-height: 40px;
  border: 1px solid var(--line);
  border-radius: 8px;
  color: var(--text-2);
  font-weight: 600;
}
.day-tabs button[aria-pressed="true"] { border-color: var(--accent); background: var(--nav-active-bg); color: var(--accent-text); }
.day-tabs button .day-count { display: block; font-size: 11px; font-weight: 400; color: var(--text-3); }
.points { margin-top: 14px; }
.point { display: flex; align-items: center; gap: 8px; padding: 6px 0; border-bottom: 1px solid var(--line-soft); }
.point input, .point select {
  min-height: 40px;
  padding: 0 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--bg);
  color: var(--text);
  font: inherit;
}
.point input { flex: 1 1 auto; min-width: 0; }
.point select { flex: 0 0 110px; }
.point-remove { flex: 0 0 44px; width: 44px; height: 44px; padding: 11px; color: var(--text-2); border-radius: 8px; }
.points-empty { padding: 12px 0; color: var(--text-2); }
.schedule-add {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 40px;
  margin-top: 10px;
  color: var(--accent-text);
  font-weight: 600;
}
.schedule-add svg { width: 20px; height: 20px; }
.schedule-add[disabled] { opacity: 0.5; cursor: not-allowed; }
.schedule-copy { margin-top: 16px; }
.schedule-copy-label { font-size: 13px; font-weight: 600; color: var(--text); }
.schedule-copy-options { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
.schedule-copy-options button { min-height: 32px; padding: 0 12px; border: 1px solid var(--line); border-radius: 16px; color: var(--text-2); font-size: 13px; }
.schedule-import { display: flex; gap: 8px; margin-top: 6px; }
.schedule-import select {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 40px;
  padding: 0 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--bg);
  color: var(--text);
  font: inherit;
}
.schedule-import button { flex: 0 0 auto; min-height: 40px; padding: 0 14px; border: 1px solid var(--line); border-radius: 8px; color: var(--accent-text); font-weight: 600; }
.schedule-import button[disabled] { opacity: 0.5; cursor: not-allowed; }
.schedule-note { margin-top: 6px; font-size: 13px; line-height: 18px; color: var(--text-2); }
.schedule-push { display: flex; align-items: center; gap: 10px; min-height: 40px; cursor: pointer; }
.schedule-push input { flex: 0 0 20px; width: 20px; height: 20px; accent-color: var(--accent-dark); }
.schedule-push small { display: block; font-size: 12px; color: var(--text-2); }
.schedule-hint { margin-top: 16px; font-size: 13px; line-height: 18px; color: var(--text-2); }
.schedule-error { margin-top: 12px; color: var(--danger); font-weight: 600; }
.schedule-status { margin-top: 12px; color: var(--accent-text); font-weight: 600; }
@container (max-width: 639px) {
  .room-grid { grid-template-columns: minmax(0, 1fr); }
  .page-rooms { padding: 8px 12px 32px; }
}
`;

const PRO_CSS = `
.page-pro { max-width: 1248px; margin: 0 auto; padding: 17px 24px 40px; }
.page-pro .floor + .floor { margin-top: 32px; }
.pro-list { display: flex; flex-direction: column; gap: 8px; margin-top: 11px; }
.pro-card {
  display: grid;
  grid-template-columns: minmax(0, 836px) minmax(0, 1fr);
  min-height: 198px;
  padding: 29px 40px 20px 40px;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--surface);
}
.pro-head { display: flex; align-items: center; height: 30px; }
.pro-head .tile { flex: 0 0 30px; width: 30px; height: 30px; padding: 5px; border-radius: 7px; }
.pro-name { min-width: 0; padding-left: 18px; font-size: 18px; color: var(--nav); overflow-wrap: anywhere; }
.pro-note { padding-left: 12px; font-size: 13px; color: var(--text-3); }
.pro-bar-wrap { position: relative; height: 6px; margin-top: 26px; }
.pro-bar {
  position: absolute;
  inset: 0;
  border: 1px solid var(--bar-line);
  border-radius: 3px;
  background: var(--surface);
}
.pro-fill { position: absolute; inset: 0 auto 0 0; border-radius: 3px; background: var(--bar); }
.pro-band {
  position: absolute;
  top: -3px;
  height: 12px;
  background: var(--band);
  border-top: 1px solid color-mix(in srgb, var(--accent) 35%, transparent);
  border-bottom: 1px solid color-mix(in srgb, var(--accent) 35%, transparent);
}
.pro-dots { position: absolute; top: 2px; border-top: 2px dotted var(--accent); }
.pro-soll { position: absolute; top: -8px; width: 2px; height: 22px; margin-left: -1px; background: var(--soll); }
.pro-marker { position: absolute; top: -8px; width: 2px; height: 22px; margin-left: -1px; background: var(--accent); }
.pro-marker::after {
  content: "";
  position: absolute;
  top: 6px;
  left: 2px;
  width: 7px;
  height: 7px;
  border-left: 1.5px solid var(--accent);
  border-bottom: 1.5px solid var(--accent);
  transform: rotate(45deg);
}
.pro-marker-label {
  position: absolute;
  top: -24px;
  transform: translateX(-50%);
  color: var(--accent-text);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}
.pro-valves { display: flex; flex-wrap: wrap; gap: 9px; margin-top: 51px; }
.pro-valve {
  width: 97px;
  height: 5px;
  border: 1px solid var(--heat);
  border-radius: 3px;
  overflow: hidden;
}
.pro-valve-fill { height: 100%; background: var(--heat); }
.pro-returns { margin: 14px 0 0; padding: 0; list-style: none; display: flex; flex-wrap: wrap; gap: 2px 18px; font-size: 12px; color: var(--text-2); }
.pro-returns b { font-weight: 600; color: var(--text); }
.pro-numbers {
  align-self: start;
  display: grid;
  grid-template-columns: 60px 40px 60px;
  grid-auto-rows: 44px;
  justify-content: end;
  align-items: center;
  margin: -6px 28px 0 0;
  padding-top: 0;
  font-size: 17px;
  text-align: center;
}
.pro-soll-value { color: var(--text-2); }
.pro-sep { color: var(--text-3); font-size: 13px; }
.pro-offset-sign { color: var(--accent); }
.pro-offset-value { color: var(--accent-text); font-weight: 600; }
.pro-effective { font-weight: 600; }
.pro-actual { font-weight: 600; text-decoration: underline; text-underline-offset: 3px; }
@container (max-width: 1100px) {
  .pro-card { grid-template-columns: minmax(0, 1fr); padding: 20px 16px; }
  .pro-numbers { justify-content: start; margin: 12px 0 0; }
  .pro-bar-wrap { margin-top: 34px; }
  .pro-valves { margin-top: 30px; }
  .page-pro { padding: 8px 16px 32px; }
}
`;

const TIMELAPSE_CSS = `
.page-timelapse { max-width: 1416px; margin: 0 auto; padding: 49px 24px 40px; }
.tl-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; }
.raise { margin-top: 18px; text-align: center; }
.raise-row { display: flex; align-items: center; justify-content: center; gap: 10px; }
.raise-icon {
  flex: 0 0 44px;
  width: 44px;
  height: 44px;
  padding: 11px;
  border: 1px solid var(--line);
  border-radius: 50%;
  color: var(--text-2);
}
.raise-icon[aria-expanded="true"] { border-color: var(--accent); color: var(--accent-text); }
.raise-time { min-width: 96px; font-size: 13px; color: var(--text-2); }
.raise-left { display: block; font-size: 15px; font-weight: 600; color: var(--text); font-variant-numeric: tabular-nums; }
.raise-keep {
  width: 100%;
  min-height: 44px;
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
}
.pro-open { width: 100%; text-align: left; border-radius: 8px; }
/* Keyboard focus scrolls a room name into view below the fixed player, not behind it */
.tl-card-open { display: block; max-width: 100%; text-align: left; scroll-margin-top: 112px; }
.tl-card.is-heating { background: var(--tint-heat); }
.tl-card.is-cooling { background: var(--tint-cool); }
.legend-heating, .legend-cooling { width: 14px; height: 10px; border-radius: 3px; border: 1px solid var(--line); }
.legend-heating { background: var(--tint-heat); }
.legend-cooling { background: var(--tint-cool); }
.page-room { max-width: 1248px; margin: 0 auto; padding: 24px 24px 40px; }
.review-card { margin-top: 16px; padding: 16px; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); }
.review-read { display: flex; flex-wrap: wrap; gap: 4px 18px; min-height: 20px; font-size: 13px; color: var(--text-2); }
.review-read b { color: var(--text); font-weight: 600; }
.review-chart { position: relative; height: 320px; margin: 12px 0 0 30px; cursor: crosshair; touch-action: pan-y; }
.review-chart svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; }
.review-grid { position: absolute; left: 0; right: 0; height: 1px; background: var(--line-soft); }
.review-grid span { position: absolute; left: -30px; top: -8px; width: 26px; text-align: right; font-size: 11px; color: var(--text-3); }
.review-valves { fill: var(--tint-heat); stroke: none; }
.review-line { fill: none; vector-effect: non-scaling-stroke; }
.review-current { stroke: var(--accent); stroke-width: 2; }
.review-target { stroke: var(--soll); stroke-width: 1.5; }
.review-cursor { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--text-2); pointer-events: none; }
.review-axis { position: relative; height: 18px; margin: 4px 0 0 30px; }
.review-axis span { position: absolute; transform: translateX(-50%); font-size: 11px; color: var(--text-3); white-space: nowrap; }
@container (max-width: 639px) {
  .page-room { padding: 12px 16px 32px; }
  .review-chart { height: 240px; }
}
.tl-title { margin: 0; font-size: 20px; font-weight: 600; line-height: 28px; color: var(--text); }
.tl-subtitle { margin-top: 6px; font-size: 13px; color: var(--text-2); }
.tl-link { flex: 0 0 auto; color: var(--accent-text); font-size: 13px; font-weight: 600; }
.tl-period { flex: 0 1 260px; min-width: 180px; font-size: 13px; color: var(--text-2); }
.tl-period label { display: block; }
.tl-period b { color: var(--text); font-weight: 600; }
.tl-period input { display: block; width: 100%; height: 28px; margin: 2px 0 0; accent-color: var(--accent); cursor: pointer; }
.tl-period-ends { display: flex; justify-content: space-between; font-size: 11px; color: var(--text-3); }
/* The player stays at the top of the scrolling area while the rooms scroll below it;
   the strip in the page color hides the cards that pass behind it */
.tl-sticky {
  position: sticky;
  /* One pixel above the edge: with a fractional position a line of the cards would show there */
  top: -1px;
  z-index: 2;
  margin: 4px -8px -8px;
  padding: 9px 8px 8px;
  background: var(--bg);
}
.player {
  display: flex;
  align-items: center;
  height: 81px;
  padding: 0 14px 0 8px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}
.play-button {
  flex: 0 0 40px;
  width: 40px;
  height: 40px;
  padding: 10px;
  border-radius: 50%;
  background: var(--accent-dark);
  color: var(--on-accent);
}
.player-time {
  flex: 0 0 192px;
  padding-left: 12px;
  color: var(--accent-text);
  font-size: 17px;
  font-weight: 600;
  white-space: nowrap;
}
.player-chart { position: relative; flex: 1 1 auto; min-width: 0; height: 70px; }
.tl-area { position: absolute; inset: 15px 0 auto; height: 23px; }
.tl-area svg { fill: var(--tint-heat); overflow: visible; }
.tl-area .tl-area-line { fill: none; stroke: color-mix(in srgb, var(--heat) 45%, var(--surface)); stroke-width: 1; vector-effect: non-scaling-stroke; }
.tl-progress {
  position: absolute;
  inset: 40px 0 auto;
  height: 16px;
  margin-top: -5px;
  cursor: pointer;
  touch-action: none;
}
.tl-progress::before {
  content: "";
  position: absolute;
  inset: 5px 0 auto;
  height: 6px;
  border-radius: 3px;
  background: var(--track);
}
:host([dark]) .tl-progress::before { background: var(--track); }
.tl-progress-fill {
  position: absolute;
  top: 5px;
  left: 0;
  height: 6px;
  border-radius: 3px;
  background: var(--accent);
}
.tl-progress-handle {
  position: absolute;
  top: 0;
  width: 16px;
  height: 16px;
  margin-left: -8px;
  border: 2px solid var(--accent);
  border-radius: 50%;
  background: #ffffff;
}
.tl-axis { position: absolute; inset: 52px 0 auto; height: 14px; }
.tl-axis span { position: absolute; transform: translateX(-50%); font-size: 10px; color: var(--text-3); white-space: nowrap; }
.tl-legend { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 20px; margin-top: 9px; font-size: 11px; color: var(--text-2); }
.tl-legend span { display: flex; align-items: center; gap: 5px; }
.legend-actual { width: 18px; height: 5px; border-radius: 3px; background: var(--accent); }
.legend-target { width: 2px; height: 11px; background: var(--soll); }
.legend-valve { width: 6px; height: 12px; border: 1px solid var(--heat); border-radius: 2px; background: linear-gradient(0deg, var(--heat) 60%, transparent 60%); }
.tl-message { margin-top: 10px; padding: 8px 12px; border-radius: 8px; background: var(--nav-active-bg); color: var(--text); font-size: 13px; }
.tl-floor-label {
  margin: 15px 0 9px 2px;
  font-size: 10.5px;
  font-weight: 500;
  letter-spacing: 1.2px;
  text-transform: uppercase;
  color: var(--text-3);
}
.tl-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
.tl-card {
  display: flex;
  height: 65px;
  padding: 8px 11px 0 11px;
  border-radius: 12px;
  background: var(--surface);
  box-shadow: 0 1px 2px rgba(26, 30, 31, 0.05);
}
.tl-card-main { position: relative; flex: 1 1 auto; min-width: 0; }
.tl-card-name { font-size: 13px; font-weight: 600; color: var(--nav); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tl-bar { position: absolute; inset: auto 0 9px; height: 6px; border: 1px solid var(--bar-line); border-radius: 3px; background: var(--surface); }
.tl-bar-fill { position: absolute; inset: auto auto 9px 0; height: 6px; border-radius: 3px; background: var(--bar); }
.tl-bar-soll { position: absolute; bottom: 3px; width: 2px; height: 18px; margin-left: -1px; background: var(--soll); }
.tl-bar-value { position: absolute; bottom: 24px; font-size: 11px; color: var(--text); white-space: nowrap; transform: translateX(-50%); }
.tl-bar-value.at-start { transform: none; }
.tl-valves { flex: 0 0 auto; display: flex; gap: 1px; margin-left: 10px; height: 44px; margin-top: 2px; }
.tl-valve { position: relative; width: 10px; height: 44px; border: 1px solid var(--heat); border-radius: 3px; overflow: hidden; background: var(--surface); }
.tl-valve-fill { position: absolute; inset: auto 0 0; background: var(--heat); }
@container (max-width: 1100px) {
  .tl-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .page-timelapse { padding: 24px 16px 32px; }
}
@container (max-width: 639px) {
  .tl-grid { grid-template-columns: minmax(0, 1fr); }
  .player { height: auto; flex-wrap: wrap; padding: 10px; }
  .tl-card-open { scroll-margin-top: 172px; }
  .player-time { flex: 1 1 auto; }
  .player-chart { flex: 1 1 100%; margin-top: 8px; }
  .tl-head { flex-direction: column; align-items: stretch; gap: 10px; }
  .tl-period { flex: 0 0 auto; }
  .tl-period input { height: 44px; }
}
`;

// -- view css --

// Touch areas of at least 44 px on phones and touch screens, without changing how anything looks
const TOUCH_CSS = `
@media (max-width: 869px), (pointer: coarse) {
  .floor-title, .floor-action, .fold-button, .play-button, .tl-link,
  .duration-options button, .confirm-actions button, .top-link { position: relative; }
  .floor-title::after, .floor-action::after, .fold-button::after, .play-button::after,
  .tl-link::after, .duration-options button::after, .confirm-actions button::after, .tl-progress::after,
  .top-link::after, .card-toggle::after {
    content: "";
    position: absolute;
  }
  .floor-title { min-width: 44px; }
  .floor-title::after { inset: -6px 0; }
  .floor-action::after { inset: -6px; }
  .fold-button::after { inset: -6px 0; }
  .fold-bar { row-gap: 12px; }
  .play-button::after { inset: -2px; }
  .top-link::after, .card-toggle::after { inset: -2px; }
  .tl-link::after { inset: -15px -6px; }
  .duration-options button::after { inset: -9px 0; }
  .confirm-actions button::after { inset: -4px 0; }
  .confirm-actions .confirm-no::after { inset: -5px 0; }
  .tl-progress::after { inset: -14px 0; }
  .tl-area, .tl-axis { pointer-events: none; }
}
`;

const STYLE = BASE_CSS + ROOMS_CSS + PRO_CSS + TIMELAPSE_CSS + TOUCH_CSS;

const Base = globalThis.HTMLElement ?? class {};

/** The Home Assistant panel element, hass is set on every state change. */
export class ContromePanel extends Base {
  constructor() {
    super();
    this._hass = null;
    this._route = null;
    this._narrow = false;
    this._period = this._readPeriod();
    // The period under the thumb while the slider is dragged, null otherwise
    this._periodPreview = null;
    this._view = VIEW_ROOMS;
    this._knownIds = [];
    this._entitiesRef = null;
    this._seen = new Map();
    this._frame = null;
    this._renderWaiting = false;
    this._drag = null;
    this._expanded = new Map();
    this._write = new Map();
    this._durations = new Map();
    this._pendingTimers = new Map();
    this._writeEntities = new Set();
    this._hiddenEntities = new Set();
    this._configLoaded = false;
    this._busy = false;
    this._configLoading = false;
    this._closedFloors = new Set();
    this._history = null;
    this._historyToken = 0;
    this._frameIndex = this._slots();
    this._playing = false;
    this._playFrame = null;
    this._scrubPointer = null;
    this._detail = null;
    this._review = null;
    this._reviewToken = 0;
    this._reviewCursor = null;
    this._editing = new Set();
    this._countdown = null;
    // The open schedule editor: { entityId, enabled, days, day, phase, problem, message,
    // others (the stored weeks of all rooms), importFrom, pushTo (entity IDs), notice }
    this._schedule = null;
    this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = STYLE;
    this.shadowRoot.append(style);
    this._app = document.createElement("div");
    this._app.className = "app";
    this.shadowRoot.append(this._app);
    this._template = document.createElement("template");
    this._globalKey = (event) => this._onGlobalKey(event);
    this.shadowRoot.addEventListener("click", (event) => this._onClick(event));
    this.shadowRoot.addEventListener("keydown", (event) => this._onKeyDown(event));
    this.shadowRoot.addEventListener("change", (event) => this._onChange(event));
    this.shadowRoot.addEventListener("input", (event) => this._onInput(event));
    this.shadowRoot.addEventListener("pointerdown", (event) => this._onPointerDown(event));
    this.shadowRoot.addEventListener("pointermove", (event) => this._onPointerMove(event));
    this.shadowRoot.addEventListener("pointerup", (event) => this._onPointerUp(event));
    this.shadowRoot.addEventListener("pointercancel", (event) => this._onPointerCancel(event));
    this.shadowRoot.addEventListener("pointerout", (event) => this._onPointerOut(event));
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    this.toggleAttribute("dark", Boolean(hass?.themes?.darkMode));
    this.toggleAttribute("sidebar-hidden", sidebarHidden(hass));
    if (!hass) return;
    if (first) this._onFirstHass();
    if (this._hassChanged(hass)) this._queueRender();
  }

  get hass() {
    return this._hass;
  }

  set narrow(narrow) {
    this._narrow = Boolean(narrow);
    this.toggleAttribute("narrow", this._narrow);
  }

  get narrow() {
    return this._narrow;
  }

  set route(route) {
    this._route = route;
    this._detail = String(route?.path ?? "").replace(/^\/+/, "").split("/")[1] || null;
    const view = this._viewFromRoute(route);
    if (view !== this._view) this._setView(view);
    this._queueRender();
  }

  get route() {
    return this._route;
  }

  set panel(panel) {
    this._panelConfig = panel;
  }

  get panel() {
    return this._panelConfig;
  }

  connectedCallback() {
    globalThis.addEventListener("keydown", this._globalKey);
    if (this._hass) this._loadConfig();
    this._queueRender();
  }

  disconnectedCallback() {
    globalThis.removeEventListener("keydown", this._globalKey);
    if (this._frame !== null) cancelAnimationFrame(this._frame);
    this._frame = null;
    this._renderWaiting = false;
    this._drag = null;
    for (const timer of this._pendingTimers.values()) clearTimeout(timer);
    this._pendingTimers.clear();
    this._stopPlayback();
    this._stopCountdown();
    // A waiting confirmation is forgotten, a pending value is shown again by the state
    this._write.clear();
  }

  _onFirstHass() {
    this._loadConfig();
  }

  /** Read the allowlist and the hidden rooms from the integration; without an answer everything stays locked. */
  async _loadConfig() {
    if (this._configLoading || !this._hass) return;
    this._configLoading = true;
    let entities = [];
    let hidden = [];
    try {
      const answer = await this._hass.callWS({ type: "controme/panel/config" });
      entities = Array.isArray(answer?.write_entities) ? answer.write_entities : [];
      hidden = Array.isArray(answer?.hidden_entities) ? answer.hidden_entities : [];
    } catch (_err) {
      entities = [];
      hidden = [];
    }
    this._configLoading = false;
    // Also without an answer: then every room is shown and locked
    this._configLoaded = true;
    this._writeEntities = new Set(entities);
    this._hiddenEntities = new Set(hidden);
    this._queueRender();
  }

  /** The rooms of Controme without the ones hidden in the options. */
  _rooms() {
    return visibleRooms(collectRooms(this._hass), this._hiddenEntities);
  }

  _texts() {
    const language = String(this._hass?.language ?? "en").toLowerCase();
    return language.startsWith("de") ? TEXTS.de : TEXTS.en;
  }

  _readPeriod() {
    try {
      return validPeriod(globalThis.localStorage?.getItem(STORAGE_PERIOD) ?? DEFAULT_PERIOD);
    } catch (_err) {
      return DEFAULT_PERIOD;
    }
  }

  /** Slots of the chosen period; the frame after the last slot is the live state. */
  _slots() {
    return periodSlots(this._period);
  }

  /** Another period: the playback stops and the history is loaded again for it. */
  _setPeriod(hours) {
    const period = validPeriod(hours);
    this._periodPreview = null;
    if (period === this._period) {
      this._render();
      return;
    }
    this._period = period;
    try {
      globalThis.localStorage?.setItem(STORAGE_PERIOD, String(period));
    } catch (_err) {
      // Private windows may refuse storage, the period then only lasts for this visit
    }
    this._stopPlayback();
    this._history = null;
    this._render();
  }

  /** While the slider moves, the view already names that period; loading waits for the release. */
  _onInput(event) {
    const field = event.target instanceof Element ? event.target.closest('[data-field="period"]') : null;
    if (!field) return;
    const hours = PERIOD_HOURS[Number(field.value)];
    if (!hours || hours === this._shownPeriod()) return;
    // Kept as state, so the re-renders during the drag do not put label and thumb back
    this._periodPreview = hours;
    this._stopPlayback();
    this._render();
  }

  _shownPeriod() {
    return this._periodPreview ?? this._period;
  }

  _syncPeriodInput() {
    const field = this.shadowRoot.querySelector('[data-field="period"]');
    const value = String(PERIOD_HOURS.indexOf(this._shownPeriod()));
    if (field && field.value !== value) field.value = value;
  }

  _viewFromRoute(route) {
    const segment = String(route?.path ?? "").replace(/^\/+/, "").split("/")[0];
    const match = Object.entries(ROUTE_SEGMENTS).find(([, value]) => value === segment);
    // Links from before the views were renamed still open their view
    return match ? match[0] : OLD_ROUTE_SEGMENTS[segment] ?? VIEW_ROOMS;
  }

  _setView(view) {
    this._view = view;
    // Leaving the time-lapse stops the playback, coming back to it loads newer data
    this._periodPreview = null;
    this._stopPlayback();
    if (view === VIEW_TIMELAPSE && this._history && Date.now() - this._history.loadedAt > HISTORY_MAX_AGE_MS) {
      this._history = null;
    }
    this._reviewCursor = null;
    if (view === VIEW_ROOM && this._review && Date.now() - this._review.loadedAt > HISTORY_MAX_AGE_MS) {
      this._review = null;
    }
  }

  _navigate(view) {
    const prefix = this._route?.prefix ?? DEFAULT_PREFIX;
    this._navigatePath(`${prefix}/${ROUTE_SEGMENTS[view]}`);
    if (view !== this._view) this._setView(view);
    this._render();
  }

  /** The review of a room, its address is the entity ID without the domain. */
  _openRoom(entityId) {
    const prefix = this._route?.prefix ?? DEFAULT_PREFIX;
    this._detail = entityId.replace(/^climate\./, "");
    this._navigatePath(`${prefix}/${ROUTE_SEGMENTS[VIEW_ROOM]}/${this._detail}`);
    if (this._view !== VIEW_ROOM) this._setView(VIEW_ROOM);
    this._render();
  }

  _navigatePath(path) {
    globalThis.history.pushState(null, "", path);
    globalThis.dispatchEvent(
      new CustomEvent("location-changed", { bubbles: true, composed: true, detail: { replace: false } })
    );
  }

  /** True if a state of a Controme entity is a new object since the last check. */
  _hassChanged(hass) {
    let changed = false;
    if (hass.entities !== this._entitiesRef) {
      this._entitiesRef = hass.entities;
      this._knownIds = Object.values(hass.entities ?? {})
        .filter((entry) => entry.platform === "controme")
        .map((entry) => entry.entity_id);
      changed = true;
      this._onEntitiesChanged();
    }
    if (hass.devices !== this._devicesRef) {
      this._devicesRef = hass.devices;
      changed = true;
    }
    if (hass.language !== this._languageRef) {
      this._languageRef = hass.language;
      changed = true;
    }
    for (const entityId of this._knownIds) {
      const stateObj = hass.states[entityId];
      if (this._seen.get(entityId) !== stateObj) {
        this._seen.set(entityId, stateObj);
        changed = true;
      }
    }
    return changed;
  }

  _onEntitiesChanged() {
    if (this._hass) this._loadConfig();
  }

  /** Bundle updates per frame and never render while a slider is being dragged. */
  _queueRender() {
    if (this._drag) {
      this._renderWaiting = true;
      return;
    }
    if (this._frame !== null) return;
    this._frame = requestAnimationFrame(() => {
      this._frame = null;
      this._render();
    });
  }

  _render() {
    if (!this._hass || !this.isConnected) return;
    if (this._drag) {
      this._renderWaiting = true;
      return;
    }
    this._renderWaiting = false;
    this._syncPending();
    this._template.innerHTML = this._renderApp();
    morph(this._app, this._template.content.firstElementChild);
    this._syncScheduleInputs();
    this._syncPeriodInput();
    this._syncCountdown();
  }

  /** The countdown changes only its own text every second, a full render follows at its end. */
  _syncCountdown() {
    const running = this.shadowRoot.querySelector(".raise-left");
    if (running && this._countdown === null) {
      this._countdown = setInterval(() => this._tickCountdown(), 1000);
    } else if (!running) {
      this._stopCountdown();
    }
  }

  _tickCountdown() {
    const now = Date.now();
    for (const element of this.shadowRoot.querySelectorAll(".raise-left")) {
      const left = Number(element.dataset.end) - now;
      if (left <= 0) {
        this._queueRender();
        return;
      }
      element.textContent = formatCountdown(left);
    }
  }

  _stopCountdown() {
    if (this._countdown !== null) clearInterval(this._countdown);
    this._countdown = null;
  }

  _renderApp() {
    const texts = this._texts();
    const view = this._view;
    const views = [VIEW_ROOMS, VIEW_PRO, VIEW_TIMELAPSE];
    const current = (name) => (name === view || (view === VIEW_ROOM && name === VIEW_PRO) ? ' aria-current="page"' : "");
    const tabs = views
      .map(
        (name) => `<button type="button" class="tab" data-action="navigate" data-view="${name}"${current(name)}>${escapeHtml(texts[name])}</button>`
      )
      .join("");
    const user = this._hass.user;
    return `<div class="app">
      <div class="column">
        <header class="topbar">
          <button type="button" class="menu-button" data-action="toggle-menu" aria-label="${escapeHtml(texts.menu)}">${icon("menu")}</button>
          <img class="topbar-logo" src="${escapeHtml(LOGO_URL)}" alt="Controme" width="127" height="24">
          <nav class="tabs" aria-label="${escapeHtml(texts.title)}">${tabs}</nav>
          <span class="spacer"></span>
          ${user?.is_admin ? `<a class="top-link" href="${CONFIG_PATH}" data-action="open-config" aria-label="${escapeHtml(texts.config)}" title="${escapeHtml(texts.config)}">${icon("cog")}</a>` : ""}
          <a class="top-link top-home" href="${HOME_PATH}" data-action="open-home" aria-label="${escapeHtml(texts.home)}" title="${escapeHtml(texts.home)}">${icon("homeAssistant")}</a>
        </header>
        <main class="main">${this._renderView(view)}</main>
      </div>
      ${this._scheduleDialog()}
    </div>`;
  }

  _renderView(view) {
    // No room before the integration said which ones are hidden, they would flash up
    if (!this._configLoaded) return `<div class="empty">${escapeHtml(this._texts().loading)}</div>`;
    const rooms = this._rooms();
    if (!rooms.length) {
      const text = collectRooms(this._hass).length ? this._texts().allHidden : this._texts().noRooms;
      return `<div class="empty">${escapeHtml(text)}</div>`;
    }
    const floors = groupFloors(rooms);
    switch (view) {
      case VIEW_ROOMS:
        return this._renderRooms(floors);
      case VIEW_PRO:
        return this._renderPro(floors);
      case VIEW_TIMELAPSE:
        return this._renderTimelapse(floors);
      case VIEW_ROOM:
        return this._renderReview(rooms);
      default:
        return `<div class="empty">${escapeHtml(this._texts()[view])} (${floors.length})</div>`;
    }
  }

  _actionTarget(event) {
    return event.target instanceof Element ? event.target.closest("[data-action]") : null;
  }

  _onClick(event) {
    const target = this._actionTarget(event);
    if (!target) return;
    switch (target.dataset.action) {
      case "navigate":
        event.preventDefault();
        this._navigate(target.dataset.view);
        break;
      case "toggle-menu":
        this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
        break;
      case "open-config":
      case "open-home":
        // With a modifier the browser opens the link itself, e.g. in a new tab
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) break;
        event.preventDefault();
        this._navigatePath(target.dataset.action === "open-home" ? HOME_PATH : CONFIG_PATH);
        break;
      case "toggle-card":
        this._toggleCard(target.dataset.room);
        break;
      case "toggle-floor":
        this._toggleFloor(target.dataset.floor);
        break;
      case "toggle-all":
        this._toggleAll(target.dataset.floor);
        break;
      case "fold-all":
        this._foldAll(target.dataset.kind, target.dataset.open === "1");
        break;
      case "duration":
        this._setDuration(target.dataset.room, Number(target.dataset.minutes));
        break;
      case "ask-reset":
        this._askRaise(target.dataset.room, "reset");
        break;
      case "ask-keep":
        this._askRaise(target.dataset.room, "keep");
        break;
      case "toggle-edit":
        this._toggleEdit(target.dataset.room);
        break;
      case "open-room":
        this._openRoom(target.dataset.room);
        break;
      case "write-confirm":
        // Only this click sends something, see writeReducer
        this._confirmWrite(target.dataset.room);
        break;
      case "write-cancel":
        this._dispatchWrite(target.dataset.room, { type: "cancel" });
        this._render();
        break;
      case "play":
        this._togglePlayback();
        break;
      case "schedule-open":
        this._openSchedule(target.dataset.room);
        break;
      case "schedule-close":
        this._closeSchedule();
        break;
      case "schedule-day":
        this._editSchedule((schedule) => ({ ...schedule, day: Number(target.dataset.day) }));
        break;
      case "schedule-add":
        this._addSchedulePoint();
        break;
      case "schedule-remove":
        this._editSchedule((schedule) => ({
          ...schedule,
          days: schedule.days.map((day, index) => (index === schedule.day ? day.filter((_point, position) => position !== Number(target.dataset.index)) : day)),
        }));
        break;
      case "schedule-copy":
        this._editSchedule((schedule) => ({ ...schedule, days: copyDay(schedule.days, schedule.day, SCHEDULE_COPY_TARGETS[target.dataset.target] ?? []) }));
        break;
      case "schedule-import":
        this._importSchedule();
        break;
      case "schedule-save":
        this._saveSchedule();
        break;
      default:
        break;
    }
  }

  /** While a raise runs, another duration opens the confirmation for the same value. */
  _setDuration(entityId, minutes) {
    this._durations.set(entityId, minutes);
    const room = this._roomOf(entityId);
    // A value set elsewhere outside the range of the slider cannot be renewed here
    const range = room && this._raiseRange(room);
    if (range && this._editing.has(entityId) && runningRaise(room, Date.now()) && room.target >= range.min && room.target <= range.max) {
      this._dispatchWrite(entityId, { type: "drag", value: room.target });
      this._dispatchWrite(entityId, { type: "release" });
    }
    this._render();
    this._revealConfirm(entityId);
  }

  /** Ending or keeping a raise opens the confirmation, only that sends something. */
  _askRaise(entityId, action) {
    const room = this._roomOf(entityId);
    if (!room) return;
    this._dispatchWrite(entityId, { type: "ask", action, value: action === "reset" ? room.returnTarget ?? room.permanentTarget : room.target });
    this._render();
    this._revealConfirm(entityId);
  }

  _toggleEdit(entityId) {
    if (this._editing.has(entityId)) this._editing.delete(entityId);
    else this._editing.add(entityId);
    this._render();
  }

  /** Cards are open until toggled. */
  _isExpanded(room) {
    return this._expanded.get(room.key) ?? true;
  }

  _toggleCard(roomKey) {
    const room = this._rooms().find((candidate) => candidate.key === roomKey);
    if (!room) return;
    this._expanded.set(roomKey, !this._isExpanded(room));
    this._render();
  }

  _toggleFloor(floorKey) {
    if (this._closedFloors.has(floorKey)) this._closedFloors.delete(floorKey);
    else this._closedFloors.add(floorKey);
    this._render();
  }

  _toggleAll(floorKey) {
    const floor = groupFloors(this._rooms()).find((candidate) => candidate.key === floorKey);
    if (!floor) return;
    const open = !floor.rooms.every((room) => this._isExpanded(room));
    for (const room of floor.rooms) this._expanded.set(room.key, open);
    this._render();
  }

  /**
   * "floors" opens or closes every floor and leaves the cards as they are.
   * "cards" opens or closes every card and opens the floors, so the change is seen.
   */
  _foldAll(kind, open) {
    const floors = groupFloors(this._rooms());
    if (kind === "cards") {
      if (this._view !== VIEW_ROOMS) return;
      this._closedFloors = new Set();
      for (const floor of floors) for (const room of floor.rooms) this._expanded.set(room.key, open);
    } else {
      this._closedFloors = new Set(open ? [] : floors.map((floor) => floor.key));
    }
    this._render();
    // The button just used is disabled now, so the focus moves to the other one of its pair
    this.shadowRoot?.querySelector(`[data-action="fold-all"][data-kind="${kind === "cards" ? "cards" : "floors"}"][data-open="${open ? "0" : "1"}"]`)?.focus();
  }

  _foldBar(floors) {
    const texts = this._texts();
    const state = foldState(floors, this._closedFloors, (room) => this._isExpanded(room));
    const button = (kind, open, label, name, done) =>
      `<button type="button" class="fold-button" data-action="fold-all" data-kind="${kind}" data-open="${open ? "1" : "0"}"${done ? " disabled" : ""}>${icon(name)}${escapeHtml(label)}</button>`;
    const group = (label, buttons) => `<div class="fold-group" role="group" aria-label="${escapeHtml(label)}">${buttons}</div>`;
    // Cards only fold in the Übersicht
    const cards = this._view === VIEW_ROOMS
      ? group(
          texts.foldCards,
          button("cards", true, texts.maximizeAll, "unfoldMore", state.floorsOpen && state.cardsOpen) +
            button("cards", false, texts.minimizeAll, "unfoldLess", state.floorsOpen && state.cardsClosed)
        )
      : "";
    // Without the cards the group of the floors names itself
    return `<div class="fold-bar"${cards ? ` role="group" aria-label="${escapeHtml(texts.foldBar)}"` : ""}>
      ${cards}
      ${group(
        texts.foldFloors,
        button("floors", true, texts.unfoldAll, "chevronDoubleDown", state.floorsOpen) +
          button("floors", false, texts.foldAll, "chevronDoubleUp", state.floorsClosed)
      )}
    </div>`;
  }

  _floorHead(floor) {
    const texts = this._texts();
    const closed = this._closedFloors.has(floor.key);
    return `<div class="floor-head">
      <button type="button" class="floor-title" data-action="toggle-floor" data-floor="${escapeHtml(floor.key)}"
        aria-expanded="${closed ? "false" : "true"}" title="${escapeHtml(texts.toggleFloor)}">
        ${escapeHtml(floor.name || texts.floorFallback)}${icon("chevronDown")}
      </button>
      <span class="spacer"></span>
      ${this._view === VIEW_ROOMS ? `<button type="button" class="floor-action" data-action="toggle-all" data-floor="${escapeHtml(floor.key)}"
        aria-label="${escapeHtml(texts.expandAll)}" title="${escapeHtml(texts.expandAll)}">${icon("chevronDoubleDown")}</button>` : ""}
    </div>`;
  }

  _renderRooms(floors) {
    const sections = floors
      .map((floor) => {
        const closed = this._closedFloors.has(floor.key);
        const cards = closed ? "" : `<div class="room-grid">${floor.rooms.map((room) => this._roomCard(room)).join("")}</div>`;
        return `<section class="floor">${this._floorHead(floor)}${cards}</section>`;
      })
      .join("");
    return `<div class="page-rooms">${this._foldBar(floors)}${sections}</div>`;
  }

  _roomCard(room) {
    const texts = this._texts();
    const expanded = this._isExpanded(room);
    const classes = ["room-card", expanded ? "is-expanded" : "", room.available ? "" : "is-unavailable"];
    return `<article class="${classes.join(" ").trim()}">
      <div class="card-head">
        ${roomIconTile(room)}
        <div class="card-title">
          <span class="card-name">${escapeHtml(room.name)}</span>
          <span class="card-target">${escapeHtml(texts.target)} <span class="card-target-value">${this._targetText(room) || "–"}</span></span>
        </div>
        <span class="card-current"><span class="sr">${escapeHtml(texts.current)} </span>${degrees(room.current) || "–"}</span>
        <button type="button" class="card-toggle" data-action="toggle-card" data-room="${escapeHtml(room.key)}"
          aria-expanded="${expanded ? "true" : "false"}" aria-label="${escapeHtml(`${room.name}: ${expanded ? texts.collapse : texts.expand}`)}">
          ${icon(expanded ? "chevronUp" : "chevronDown")}
        </button>
      </div>
      ${expanded ? `<div class="card-body">${this._cardControls(room)}</div>` : ""}
    </article>`;
  }

  _targetText(room) {
    const state = this._write.get(room.climateId);
    if (state && isNumber(state.value)) {
      return `<span class="is-editing">${degrees(state.value)}</span>`;
    }
    return degrees(room.target);
  }

  _cardControls(room) {
    const texts = this._texts();
    if (!room.available) {
      return `<div class="card-note"><strong>${escapeHtml(texts.unavailable)}</strong><span>${escapeHtml(texts.unavailableHint)}</span></div>`;
    }
    const allowed = this._writeEntities.has(room.climateId);
    const range = this._raiseRange(room);
    if (!range) return "";
    const state = this._write.get(room.climateId) ?? WRITE_IDLE;
    const shown = isNumber(state.value) ? state.value : Math.min(range.max, Math.max(range.min, room.target));
    return `${this._sliderHtml(room, range, shown, allowed, state)}${this._afterHtml(room)}${this._belowSlider(room, range, allowed, state)}${this._scheduleRow(room, allowed)}`;
  }

  _timeZone() {
    return this._hass?.config?.time_zone;
  }

  /** Time of day in the time zone of Home Assistant, with the short weekday if it is not today. */
  _timeText(at, sameDayText, otherDayText, temperature) {
    const language = String(this._hass.language ?? "en");
    const moment = zonedParts(at, this._timeZone());
    const value = `${formatComma(temperature, 1, language)}°`;
    if (moment.date === zonedParts(Date.now(), this._timeZone()).date) return sameDayText(value, moment.time);
    return otherDayText(value, this._weekdayNames()[moment.weekday] ?? "", moment.time);
  }

  /** The next switching point of the room and, for released rooms, the editor. */
  _scheduleRow(room, allowed) {
    if (!allowed && !room.hasSchedule) return "";
    const texts = this._texts();
    const next = scheduleNext(room);
    let text = "";
    if (room.hasSchedule && !allowed) text = texts.schedulePaused;
    else if (next) text = this._timeText(next.at, texts.scheduleNext, texts.scheduleNextDay, next.temperature);
    else if (room.hasSchedule) text = texts.scheduleOff;
    const button = allowed
      ? `<button type="button" class="schedule-open" data-action="schedule-open" data-room="${escapeHtml(room.climateId)}" aria-label="${escapeHtml(`${room.name}: ${texts.scheduleOpen}`)}">${escapeHtml(texts.schedule)}</button>`
      : "";
    return `<div class="schedule-row">
      ${text ? `<span class="schedule-icon">${icon("clock")}</span>` : ""}
      <span class="schedule-text">${text ? `<strong>${escapeHtml(texts.schedule)}:</strong> ${escapeHtml(text)}` : ""}</span>
      ${button}
    </div>`;
  }

  /** Short weekday names, Monday first, in the language of the user. */
  _weekdayNames() {
    const format = new Intl.DateTimeFormat(String(this._hass.language ?? "en"), { weekday: "short" });
    // 1 January 2024 was a Monday
    return Array.from({ length: SCHEDULE_DAYS }, (_value, index) => format.format(new Date(2024, 0, 1 + index)).replace(".", ""));
  }

  async _openSchedule(entityId) {
    const room = this._roomOf(entityId);
    if (!room || !this._writeEntities.has(entityId)) return;
    // A save in flight belongs to the open editor, no other room may take its place
    if (this._schedule?.phase === "saving") return;
    const today = zonedParts(Date.now(), this._timeZone()).weekday;
    this._schedule = { entityId, enabled: true, days: emptyWeek(), day: today >= 0 ? today : 0, phase: "loading", problem: null, message: "", others: {}, importFrom: "", pushTo: [], notice: "" };
    this._render();
    let raw = null;
    let others = {};
    let failed = false;
    try {
      const answer = await this._hass.callWS({ type: "controme/panel/schedules" });
      others = answer?.schedules ?? {};
      raw = others[entityId] ?? null;
    } catch (err) {
      failed = true;
      // Without the stored week nothing may be edited or saved, it would replace that week
      const message = errorText(err, await this._loadErrorTexts());
      if (this._schedule?.entityId === entityId && this._schedule.phase === "loading") this._schedule = { ...this._schedule, phase: "loadError", message };
    }
    // A late answer of an earlier opening must not undo edits or a save of this one
    if (this._schedule?.entityId !== entityId || (!failed && this._schedule.phase !== "loading")) return;
    if (!failed) this._schedule = { ...this._schedule, ...normalizeSchedule(raw), others, phase: "edit" };
    this._render();
    this.shadowRoot.querySelector(".dialog-close")?.focus();
  }

  _closeSchedule() {
    if (!this._schedule || this._schedule.phase === "saving") return;
    const entityId = this._schedule.entityId;
    this._schedule = null;
    this._render();
    [...this.shadowRoot.querySelectorAll(".schedule-open")].find((button) => button.dataset.room === entityId)?.focus();
  }

  /** Change the open editor; nothing is stored or sent before "Speichern". */
  _editSchedule(change, notice = "") {
    if (!this._schedule || ["saving", "loading", "loadError"].includes(this._schedule.phase)) return;
    this._schedule = { ...change(this._schedule), problem: null, phase: "edit", message: "", notice };
    this._render();
  }

  _addSchedulePoint() {
    const schedule = this._schedule;
    if (!schedule) return;
    const day = schedule.days[schedule.day];
    if (day.length >= SCHEDULE_MAX_POINTS) return;
    const point = newPoint(day, this._roomOf(schedule.entityId)?.target);
    if (!point) return;
    this._editSchedule((current) => ({
      ...current,
      days: current.days.map((points, index) => (index === current.day ? [...points, point] : points)),
    }));
  }

  /** Take the switching points of the chosen room into the editor; "Aktiv" stays as it is. */
  _importSchedule() {
    const from = this._schedule?.importFrom;
    const source = this._schedule?.others?.[from];
    if (!source) return;
    const name = this._roomOf(from)?.name ?? from;
    this._editSchedule((schedule) => ({ ...schedule, days: normalizeSchedule(source).days, importFrom: "" }), this._texts().scheduleImported(name));
    // The button just used is disabled again, so the focus moves to the shown day
    this.shadowRoot.querySelector('[data-action="schedule-day"][aria-pressed="true"]')?.focus();
  }

  _onChange(event) {
    const field = event.target instanceof Element ? event.target.closest("[data-field]") : null;
    if (field?.dataset.field === "period") {
      this._setPeriod(PERIOD_HOURS[Number(field.value)]);
      return;
    }
    if (!field || !this._schedule) return;
    if (field.dataset.field === "enabled") {
      this._editSchedule((schedule) => ({ ...schedule, enabled: field.checked }));
      return;
    }
    if (field.dataset.field === "import") {
      this._editSchedule((schedule) => ({ ...schedule, importFrom: field.value }));
      return;
    }
    if (field.dataset.field === "push") {
      const target = field.dataset.room;
      this._editSchedule((schedule) => ({
        ...schedule,
        pushTo: field.checked ? [...new Set([...schedule.pushTo, target])] : schedule.pushTo.filter((entityId) => entityId !== target),
      }));
      return;
    }
    const position = Number(field.dataset.index);
    const value = field.dataset.field === "temperature" ? Number(field.value) : field.value;
    this._editSchedule((schedule) => ({
      ...schedule,
      days: schedule.days.map((day, index) => (index === schedule.day
        ? day.map((point, place) => (place === position ? { ...point, [field.dataset.field]: value } : point))
        : day)),
    }));
  }

  /** Re-rendering reuses inputs for other rows, so their values follow the editor state. */
  _syncScheduleInputs() {
    const schedule = this._schedule;
    if (!schedule) return;
    const focused = this.shadowRoot.activeElement;
    for (const element of this.shadowRoot.querySelectorAll(".point [data-field]")) {
      if (element === focused) continue;
      const point = schedule.days[schedule.day]?.[Number(element.dataset.index)];
      if (!point) continue;
      const value = element.dataset.field === "temperature" ? point.temperature.toFixed(1) : point.time;
      if (element.value !== value) element.value = value;
    }
    const enabled = this.shadowRoot.querySelector('[data-field="enabled"]');
    if (enabled && enabled.checked !== schedule.enabled) enabled.checked = schedule.enabled;
    const source = this.shadowRoot.querySelector('[data-field="import"]');
    if (source && source !== focused && source.value !== schedule.importFrom) source.value = schedule.importFrom;
    for (const box of this.shadowRoot.querySelectorAll('[data-field="push"]')) {
      const checked = schedule.pushTo.includes(box.dataset.room);
      if (box.checked !== checked) box.checked = checked;
    }
  }

  /** The rooms the open week is also saved to: chosen, still there and still allowed. */
  _pushTargets(schedule) {
    return pushTargets(schedule.others, this._rooms(), this._writeEntities, schedule.entityId)
      .filter((target) => schedule.pushTo.includes(target.entityId));
  }

  async _saveSchedule() {
    const schedule = this._schedule;
    if (!schedule || ["saving", "loading", "loadError"].includes(schedule.phase)) return;
    const targets = this._pushTargets(schedule);
    // An empty week removes a schedule, that must not happen to other rooms by the way
    const problem = pushProblem(schedule.days, targets.length);
    if (problem) {
      this._schedule = { ...schedule, problem };
      this._render();
      return;
    }
    this._schedule = { ...schedule, phase: "saving", problem: null, message: "", notice: "" };
    this._render();
    // Only the editor that started this save may be changed by its result
    const mine = () => this._schedule?.entityId === schedule.entityId && this._schedule.phase === "saving";
    const days = schedule.days.map((day) => [...day].sort((a, b) => a.time.localeCompare(b.time)));
    const save = (entityId) => this._hass.callWS({ type: "controme/panel/save_schedule", entity_id: entityId, enabled: schedule.enabled, days });
    try {
      await save(schedule.entityId);
    } catch (err) {
      const message = errorText(err, await this._loadErrorTexts());
      if (!mine()) return;
      this._schedule = { ...this._schedule, phase: "error", message };
      // The allowlist may have changed in the meantime
      this._loadConfig();
      this._render();
      return;
    }
    // One room after the other: a refused room does not stop the others
    const failed = [];
    const stored = { [schedule.entityId]: { enabled: schedule.enabled, days } };
    for (const target of targets) {
      try {
        await save(target.entityId);
        stored[target.entityId] = { enabled: schedule.enabled, days };
      } catch (err) {
        failed.push({ ...target, message: errorText(err, await this._loadErrorTexts()) });
      }
    }
    if (!mine()) return;
    if (!failed.length) {
      this._schedule = { ...this._schedule, phase: "edit" };
      this._closeSchedule();
      return;
    }
    // Only the refused rooms stay chosen, so saving again repeats just those
    this._schedule = {
      ...this._schedule,
      phase: "pushError",
      others: { ...this._schedule.others, ...stored },
      ...pushOutcome(failed, this._texts().schedulePushFailed),
    };
    this._loadConfig();
    this._render();
  }

  _scheduleDialog() {
    const schedule = this._schedule;
    if (!schedule) return "";
    const texts = this._texts();
    const room = this._roomOf(schedule.entityId);
    const name = room?.name ?? schedule.entityId;
    const language = String(this._hass.language ?? "en");
    const locked = ["loading", "saving", "loadError"].includes(schedule.phase);
    const names = this._weekdayNames();
    const pushCount = this._pushTargets(schedule).length;
    let body;
    if (schedule.phase === "loading") {
      body = `<div class="schedule-status" role="status">${escapeHtml(texts.scheduleLoading)}</div>`;
    } else if (schedule.phase === "loadError") {
      body = `<div class="schedule-error" role="alert">${escapeHtml(texts.scheduleLoadFailed)}${schedule.message ? ` · ${escapeHtml(schedule.message)}` : ""}</div>`;
    } else {
      const day = schedule.days[schedule.day] ?? [];
      const tabs = names.map((dayName, index) => `<button type="button" data-action="schedule-day" data-day="${index}" aria-pressed="${index === schedule.day ? "true" : "false"}">
          ${escapeHtml(dayName)}<span class="day-count">${schedule.days[index].length || "–"}</span></button>`).join("");
      const options = (selected) => {
        let html = "";
        for (let value = SCHEDULE_MIN_TEMP; value <= SCHEDULE_MAX_TEMP; value += TEMP_STEP) {
          html += `<option value="${value.toFixed(1)}"${value === selected ? " selected" : ""}>${escapeHtml(formatComma(value, 1, language))} °C</option>`;
        }
        return html;
      };
      const points = day.length
        ? day.map((point, index) => `<div class="point">
            <input type="time" step="60" required data-field="time" data-index="${index}" value="${escapeHtml(point.time)}" aria-label="${escapeHtml(`${texts.scheduleTime} ${index + 1}`)}"${locked ? " disabled" : ""}>
            <select data-field="temperature" data-index="${index}" aria-label="${escapeHtml(`${texts.scheduleTemperature} ${index + 1}`)}"${locked ? " disabled" : ""}>${options(point.temperature)}</select>
            <button type="button" class="point-remove" data-action="schedule-remove" data-index="${index}" aria-label="${escapeHtml(texts.scheduleRemove)}" title="${escapeHtml(texts.scheduleRemove)}">${icon("delete")}</button>
          </div>`).join("")
        : `<div class="points-empty">${escapeHtml(texts.scheduleEmptyDay)}</div>`;
      const copy = Object.keys(SCHEDULE_COPY_TARGETS).map((key) => `<button type="button" data-action="schedule-copy" data-target="${key}">${escapeHtml(texts.scheduleCopyTargets[key])}</button>`).join("");
      const status = schedule.phase === "saving"
        ? `<div class="schedule-status" role="status">${escapeHtml(texts.scheduleSaving)}</div>`
        : schedule.problem
          ? `<div class="schedule-error" role="alert">${escapeHtml(texts.scheduleProblems[schedule.problem])}</div>`
          : schedule.phase === "error"
            ? `<div class="schedule-error" role="alert">${escapeHtml(texts.scheduleSaveFailed)}${schedule.message ? ` · ${escapeHtml(schedule.message)}` : ""}</div>`
            : schedule.phase === "pushError"
              ? `<div class="schedule-error" role="alert">${escapeHtml(schedule.message)}</div>`
              : schedule.notice
                ? `<div class="schedule-status" role="status">${escapeHtml(schedule.notice)}</div>`
                : "";
      const rooms = this._rooms();
      const sources = importSources(schedule.others, rooms, schedule.entityId);
      const importHtml = sources.length
        ? `<div class="schedule-copy"><div class="schedule-copy-label">${escapeHtml(texts.scheduleImport)}</div>
            <div class="schedule-import">
              <select data-field="import" aria-label="${escapeHtml(texts.scheduleImport)}"${locked ? " disabled" : ""}>
                <option value="">${escapeHtml(texts.scheduleImportChoose)}</option>
                ${sources.map((source) => `<option value="${escapeHtml(source.entityId)}"${source.entityId === schedule.importFrom ? " selected" : ""}>${escapeHtml(source.name)}</option>`).join("")}
              </select>
              <button type="button" data-action="schedule-import"${locked || !sources.some((source) => source.entityId === schedule.importFrom) ? " disabled" : ""}>${escapeHtml(texts.scheduleImportApply)}</button>
            </div>
            <div class="schedule-note">${escapeHtml(texts.scheduleImportHint)}</div></div>`
        : "";
      const targets = pushTargets(schedule.others, rooms, this._writeEntities, schedule.entityId);
      const pushHtml = targets.length
        ? `<div class="schedule-copy" role="group" aria-label="${escapeHtml(texts.schedulePush)}"><div class="schedule-copy-label">${escapeHtml(texts.schedulePush)}</div>
            ${targets.map((target) => `<label class="schedule-push"><input type="checkbox" data-field="push" data-room="${escapeHtml(target.entityId)}"${schedule.pushTo.includes(target.entityId) ? " checked" : ""}${locked ? " disabled" : ""}>
              <span>${escapeHtml(target.name)}${target.hasSchedule ? `<small>${escapeHtml(texts.schedulePushReplaces)}</small>` : ""}</span></label>`).join("")}</div>`
        : "";
      body = `<label class="schedule-enabled"><input type="checkbox" data-field="enabled"${schedule.enabled ? " checked" : ""}${locked ? " disabled" : ""}>${escapeHtml(texts.scheduleActive)}</label>
        <div class="day-tabs" role="group" aria-label="${escapeHtml(texts.scheduleDays)}">${tabs}</div>
        <div class="points">${points}</div>
        <button type="button" class="schedule-add" data-action="schedule-add"${day.length >= SCHEDULE_MAX_POINTS || locked ? " disabled" : ""}>${icon("plus")}${escapeHtml(texts.scheduleAdd)}</button>
        <div class="schedule-copy"><div class="schedule-copy-label">${escapeHtml(texts.scheduleCopy)}</div><div class="schedule-copy-options">${copy}</div></div>
        ${importHtml}
        ${pushHtml}
        <div class="schedule-hint">${escapeHtml(texts.scheduleHint)}</div>
        ${status}`;
    }
    return `<div class="dialog-backdrop">
      <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="schedule-title">
        <div class="dialog-head">
          <span class="dialog-title" id="schedule-title">${escapeHtml(texts.scheduleTitle(name))}</span>
          <button type="button" class="dialog-close" data-action="schedule-close" aria-label="${escapeHtml(texts.scheduleClose)}" title="${escapeHtml(texts.scheduleClose)}">${icon("close")}</button>
        </div>
        <div class="dialog-body">${body}</div>
        <div class="dialog-foot">
          <button type="button" class="confirm-no" data-action="schedule-close"${schedule.phase === "saving" ? " disabled" : ""}>${escapeHtml(texts.cancel)}</button>
          <button type="button" class="confirm-yes" data-action="schedule-save"${locked ? " disabled" : ""}>${escapeHtml(pushCount ? texts.scheduleSavePush(pushCount + 1) : texts.scheduleSave)}</button>
        </div>
      </div>
    </div>`;
  }

  _raiseRange(room) {
    return sliderRange(raiseBase(room.target, room.permanentTarget, room.temporaryMode), room.maxTemp ?? undefined);
  }

  /** "Danach" only with the real values of the firmware, see afterTemporary. */
  _afterHtml(room) {
    const after = afterTemporary(room.returnTarget ?? room.permanentTarget, room.temporaryUntil, room.temporaryMode, Date.now());
    if (!after) return "";
    const texts = this._texts();
    const language = String(this._hass.language ?? "en");
    const end = new Date(after.end);
    const pad = (value) => String(value).padStart(2, "0");
    const time = `${pad(end.getHours())}:${pad(end.getMinutes())}`;
    const temperature = `${formatComma(after.temperature, 1, language)}°`;
    const sameDay = end.toDateString() === new Date(Date.now()).toDateString();
    const text = sameDay
      ? texts.afterAt(temperature, time)
      : texts.afterAtDay(temperature, new Intl.DateTimeFormat(language, { weekday: "short" }).format(end).replace(".", ""), time);
    return `<div class="card-note"><strong>${escapeHtml(texts.after)}</strong><span>${escapeHtml(text)}</span></div>`;
  }

  _sliderHtml(room, range, value, allowed, state) {
    const texts = this._texts();
    const usable = allowed && range.max > range.min && (state.phase === "idle" || state.phase === "drag" || state.phase === "confirm" || state.phase === "error");
    const ratio = ratioFromValue(value, range);
    const label = allowed ? `${room.name}: ${texts.raise}` : `${room.name}: ${texts.readOnly}`;
    const ends = `<div class="slider-label"><span>${escapeHtml(texts.raise)}</span><span>${degrees(range.min)} – ${degrees(range.max)}</span></div>`;
    return `${allowed && range.max > range.min ? ends : ""}<div class="slider${usable ? "" : " is-locked"}" data-room="${escapeHtml(room.climateId)}">
      <div class="slider-track"><div class="slider-fill" style="width:calc(13px + (100% - 26px) * ${ratio.toFixed(4)})"></div></div>
      <div class="slider-handle" role="slider" tabindex="${usable ? "0" : "-1"}" data-role="handle"
        style="left:calc((100% - 26px) * ${ratio.toFixed(4)})"
        aria-label="${escapeHtml(label)}" aria-valuemin="${range.min}" aria-valuemax="${range.max}" aria-valuenow="${value}"
        aria-valuetext="${escapeHtml(degrees(value))}"${usable ? "" : ' aria-disabled="true"'}></div>
    </div>`;
  }

  _belowSlider(room, range, allowed, state) {
    const texts = this._texts();
    if (!allowed) {
      return `<div class="card-note"><strong><span class="note-lock">${icon("lock")}</span>${escapeHtml(texts.readOnly)}</strong><span>${escapeHtml(texts.readOnlyHint)}</span></div>${this._raiseHtml(room, false)}`;
    }
    if (state.phase === "sending" || state.phase === "pending") {
      return `<div class="card-note note-pending" role="status"><strong>${escapeHtml(texts.pending)}</strong><span>${escapeHtml(texts.pendingHint)}</span></div>`;
    }
    const running = runningRaise(room, Date.now());
    const raise = this._raiseHtml(room, true);
    const duration = this._durationOf(room.climateId);
    const options = DURATIONS.map(
      (minutes) => `<button type="button" data-action="duration" data-room="${escapeHtml(room.climateId)}" data-minutes="${minutes}"
        aria-pressed="${minutes === duration ? "true" : "false"}">${escapeHtml(texts.durations[minutes])}</button>`
    ).join("");
    const error = state.phase === "error"
      ? `<div class="card-note note-error" role="alert"><strong>${escapeHtml(texts.writeFailed)}</strong>${state.message ? `<span>${escapeHtml(state.message)}</span>` : ""}</div>`
      : "";
    const temperature = isNumber(state.value) ? `${state.value.toFixed(1)} °C` : "";
    const questionText = state.action === "reset"
      ? texts.confirmReset(room.name, temperature)
      : state.action === "keep"
        ? texts.confirmKeep(room.name, temperature)
        : texts.confirmQuestion(room.name, temperature, texts.durations[duration]);
    const question = state.phase === "confirm"
      ? `<div class="confirm" role="group">
          <div class="confirm-text">${escapeHtml(questionText)}</div>
          <div class="confirm-actions">
            <button type="button" class="confirm-yes" data-action="write-confirm" data-room="${escapeHtml(room.climateId)}">${escapeHtml(texts.confirm)}</button>
            <button type="button" class="confirm-no" data-action="write-cancel" data-room="${escapeHtml(room.climateId)}">${escapeHtml(texts.cancel)}</button>
          </div>
        </div>`
      : "";
    if (range.max <= range.min) {
      return `${raise}<div class="card-note"><span>${escapeHtml(texts.maxReached)}</span></div>${question}${error}`;
    }
    const chips = !running || this._editing.has(room.climateId) || (state.phase === "confirm" && !state.action)
      ? `<div class="duration" role="group" aria-label="${escapeHtml(texts.duration)}">
      <div class="duration-label">${escapeHtml(texts.duration)}</div>
      <div class="duration-options">${options}</div>
    </div>`
      : "";
    return `${raise}${chips}${question}${error}`;
  }

  /** The running raise of a room; only a released room gets the buttons. */
  _raiseHtml(room, allowed) {
    const now = Date.now();
    const running = runningRaise(room, now);
    if (!running) return "";
    const texts = this._texts();
    const time = running.overdue
      ? escapeHtml(texts.raiseOverdue)
      : `${escapeHtml(texts.raiseLeft)}<span class="raise-left" data-end="${running.end}">${formatCountdown(running.end - now)}</span>`;
    if (!allowed) return `<div class="raise"><div class="raise-time">${time}</div></div>`;
    const id = escapeHtml(room.climateId);
    const editing = this._editing.has(room.climateId);
    return `<div class="raise">
      <div class="raise-row">
        <button type="button" class="raise-icon" data-action="ask-reset" data-room="${id}" aria-label="${escapeHtml(texts.raiseReset)}" title="${escapeHtml(texts.raiseReset)}">${icon("close")}</button>
        <div class="raise-time">${time}</div>
        <button type="button" class="raise-icon" data-action="toggle-edit" data-room="${id}" aria-expanded="${editing ? "true" : "false"}" aria-label="${escapeHtml(texts.raiseEdit)}" title="${escapeHtml(texts.raiseEdit)}">${icon("pencil")}</button>
      </div>
      <button type="button" class="raise-keep" data-action="ask-keep" data-room="${id}">${escapeHtml(texts.raiseKeep)}</button>
    </div>`;
  }

  _durationOf(entityId) {
    return this._durations.get(entityId) ?? DEFAULT_DURATION;
  }

  _roomOf(entityId) {
    return this._rooms().find((room) => room.climateId === entityId);
  }

  _writeContext(room) {
    const range = this._raiseRange(room);
    return {
      allowed: this._writeEntities.has(room.climateId),
      available: room.available,
      busy: this._busy,
      // The unchanged value is the current target, also if the range starts below it
      base: range ? room.target : null,
      min: range ? range.min : 0,
      max: range ? range.max : 0,
      duration: this._durationOf(room.climateId),
      renew: this._editing.has(room.climateId) && Boolean(runningRaise(room, Date.now())),
    };
  }

  /** Run an event of the write state machine for a room; only "confirm" can return a value to send. */
  _dispatchWrite(entityId, event) {
    const room = this._roomOf(entityId);
    if (!room) return null;
    const state = this._write.get(entityId) ?? WRITE_IDLE;
    const result = writeReducer(state, event, this._writeContext(room));
    if (result.state.phase === "idle") this._write.delete(entityId);
    else this._write.set(entityId, result.state);
    return result;
  }

  async _confirmWrite(entityId) {
    const result = this._dispatchWrite(entityId, { type: "confirm" });
    if (!result?.send) {
      this._render();
      return;
    }
    this._busy = true;
    this._render();
    try {
      await this._hass.callWS(
        result.send.action
          ? { type: `controme/panel/${result.send.action}_temporary_temperature`, entity_id: entityId, temperature: result.send.temperature }
          : {
              type: "controme/panel/set_temporary_temperature",
              entity_id: entityId,
              temperature: result.send.temperature,
              duration: result.send.duration,
            }
      );
      this._editing.delete(entityId);
      this._dispatchWrite(entityId, { type: "sent" });
      this._pendingTimers.set(entityId, setTimeout(() => {
        this._pendingTimers.delete(entityId);
        this._dispatchWrite(entityId, { type: "timeout" });
        this._queueRender();
      }, PENDING_TIMEOUT_MS));
    } catch (err) {
      this._dispatchWrite(entityId, { type: "failed", message: errorText(err, await this._loadErrorTexts()) });
      // The allowlist may have changed in the meantime
      this._loadConfig();
    } finally {
      this._busy = false;
      this._queueRender();
    }
  }

  /** The translations of the integration's errors, the same texts as for service errors. */
  async _loadErrorTexts() {
    try {
      return await this._hass.loadBackendTranslation("exceptions", "controme");
    } catch (_err) {
      return null;
    }
  }

  /** End the "being applied" display as soon as the state reports the sent value. */
  _syncPending() {
    for (const [entityId, state] of [...this._write]) {
      if (state.phase !== "pending") continue;
      const room = this._roomOf(entityId);
      if (!room) continue;
      this._dispatchWrite(entityId, { type: "target", value: room.target });
      if (!this._write.has(entityId) && this._pendingTimers.has(entityId)) {
        clearTimeout(this._pendingTimers.get(entityId));
        this._pendingTimers.delete(entityId);
      }
    }
  }

  _renderPro(floors) {
    const sections = floors
      .map((floor) => {
        const closed = this._closedFloors.has(floor.key);
        const cards = closed ? "" : `<div class="pro-list">${floor.rooms.map((room) => this._proCard(room)).join("")}</div>`;
        return `<section class="floor">${this._floorHead(floor)}${cards}</section>`;
      })
      .join("");
    return `<div class="page-pro">${this._foldBar(floors)}${sections}</div>`;
  }

  _proCard(room, linked = true) {
    const texts = this._texts();
    const hass = this._hass;
    const current = stateNumber(hass, room.sensors.current) ?? (room.available ? room.current : null);
    const target = stateNumber(hass, room.sensors.target) ?? (room.available ? room.target : null);
    const offset = stateNumber(hass, room.sensors.total_offset);
    const effective = effectiveTarget(target, offset);
    const deviation = stateNumber(hass, room.sensors.control_deviation);
    const note = room.available ? "" : `<span class="pro-note">${escapeHtml(texts.unavailable)}</span>`;
    const head = `${roomIconTile(room)}<span class="pro-name">${escapeHtml(room.name)}</span>${note}`;
    return `<article class="pro-card">
      <div>
        ${linked
          ? `<button type="button" class="pro-head pro-open" data-action="open-room" data-room="${escapeHtml(room.climateId)}" title="${escapeHtml(texts.reviewOpen)}">${head}</button>`
          : `<div class="pro-head">${head}</div>`}
        ${this._proBar(current, target, effective)}
        ${room.available ? this._proValves(room) : ""}
        ${this._proReturns(room)}
      </div>
      <div class="pro-numbers">${this._proNumbers(current, target, offset, effective, deviation)}</div>
    </article>`;
  }

  _proBar(current, target, effective) {
    const texts = this._texts();
    const position = (value) => scalePercent(value).toFixed(3);
    const parts = [];
    if (isNumber(current)) {
      parts.push(`<div class="pro-fill" style="width:${position(current)}%" title="${escapeHtml(texts.actual)}: ${formatComma(current, 2, this._hass.language)}°"></div>`);
    }
    if (isNumber(effective) && isNumber(target)) {
      const low = Math.min(scalePercent(effective), scalePercent(target));
      const high = Math.max(scalePercent(effective), scalePercent(target));
      parts.push(`<div class="pro-band" style="left:${low.toFixed(3)}%;width:${(high - low).toFixed(3)}%"></div>`);
      if (isNumber(current) && current < effective) {
        const start = scalePercent(current);
        parts.push(`<div class="pro-dots" style="left:${start.toFixed(3)}%;width:${(scalePercent(effective) - start).toFixed(3)}%"></div>`);
      }
      const label = `${formatComma(effective, 1, this._hass.language)}°`;
      parts.push(`<div class="pro-marker" style="left:${position(effective)}%" title="${escapeHtml(texts.effective)}"></div>`);
      parts.push(`<div class="pro-marker-label" style="left:${position(effective)}%">${label}</div>`);
    }
    if (isNumber(target)) {
      parts.push(`<div class="pro-soll" style="left:${position(target)}%" title="${escapeHtml(texts.soll)}: ${formatComma(target, 2, this._hass.language)}°"></div>`);
    }
    return `<div class="pro-bar-wrap"><div class="pro-bar"></div>${parts.join("")}</div>`;
  }

  _proValves(room) {
    if (!room.outputs) return "";
    const texts = this._texts();
    const bars = Object.entries(room.outputs)
      .map(([key, raw]) => {
        const value = toNumber(raw);
        const width = value === null ? 0 : Math.min(100, Math.max(0, value));
        return `<div class="pro-valve" title="${escapeHtml(texts.output)} ${escapeHtml(key)}: ${escapeHtml(raw)}"><div class="pro-valve-fill" style="width:${width}%"></div></div>`;
      })
      .join("");
    return `<div class="pro-valves">${bars}</div>`;
  }

  /** Return temperatures are their own list, Controme does not assign them to an output. */
  _proReturns(room) {
    const items = room.returns
      .map((entityId) => {
        const value = stateNumber(this._hass, entityId);
        if (value === null) return "";
        const name = withoutRoomPrefix(this._hass.states[entityId]?.attributes?.friendly_name, room);
        return `<li>${escapeHtml(name || this._texts().returnFlow)} <b>${value.toFixed(2)}°</b></li>`;
      })
      .join("");
    return items ? `<ul class="pro-returns">${items}</ul>` : "";
  }

  _proNumbers(current, target, offset, effective, deviation) {
    const texts = this._texts();
    const padded = (value) => value.toFixed(2).padStart(5, "0");
    const rows = [];
    if (isNumber(target)) {
      rows.push(`<span class="pro-soll-value" title="${escapeHtml(texts.soll)}">${target.toFixed(2)}</span>`);
      if (isNumber(offset)) {
        rows.push(`<span class="pro-sep pro-offset-sign">${offset < 0 ? "+" : "−"}</span>`);
        rows.push(`<span class="pro-offset-value" title="${escapeHtml(texts.offset)}">${padded(Math.abs(offset))}</span>`);
      } else {
        rows.push("<span></span><span></span>");
      }
    }
    if (isNumber(effective) || isNumber(current)) {
      const deviationText = isNumber(deviation) ? ` · ${texts.deviation}: ${deviation.toFixed(2)} K` : "";
      const comparison = isNumber(effective) && isNumber(current)
        ? effective > current ? "&gt;" : effective < current ? "&lt;" : "="
        : "";
      rows.push(isNumber(effective) ? `<span class="pro-effective" title="${escapeHtml(texts.effective)}">${effective.toFixed(2)}</span>` : "<span></span>");
      rows.push(`<span class="pro-sep">${comparison}</span>`);
      rows.push(isNumber(current) ? `<span class="pro-actual" title="${escapeHtml(texts.actual + deviationText)}">${current.toFixed(2)}</span>` : "<span></span>");
    }
    return rows.join("");
  }

  /** One room: its current values as in Details and below them the last 48 hours. */
  _renderReview(rooms) {
    const texts = this._texts();
    const back = `<a class="tl-link" href="#" data-action="navigate" data-view="${VIEW_PRO}">‹ ${escapeHtml(texts.reviewBack)}</a>`;
    const room = rooms.find((candidate) => candidate.climateId === `climate.${this._detail}`);
    if (!room) return `<div class="page-room">${back}<div class="empty">${escapeHtml(texts.roomMissing)}</div></div>`;
    if (this._review?.key !== room.key) this._loadReview(room);
    return `<div class="page-room">
      <div class="tl-head">
        <div>
          <h1 class="tl-title">${escapeHtml(texts.reviewTitle)}</h1>
          <div class="tl-subtitle">${escapeHtml(texts.reviewSubtitle)}</div>
        </div>
        ${back}
      </div>
      <div class="pro-list" style="margin-top:16px">${this._proCard(room, false)}</div>
      ${this._reviewChart(room)}
    </div>`;
  }

  async _loadReview(room) {
    const token = (this._reviewToken += 1);
    const windowEnd = Date.now();
    const windowStart = windowEnd - REVIEW_SLOTS * SLOT_MS;
    const source = this._historySources([room]).get(room.key);
    const ids = [...new Set([source.current, source.target, ...source.valves].filter(Boolean))];
    this._review = { key: room.key, state: "loading", loadedAt: windowEnd, windowStart, source, series: new Map() };
    let state = "ready";
    const series = new Map();
    try {
      const answer = ids.length
        ? await this._hass.callWS({
            type: "recorder/statistics_during_period",
            start_time: new Date(windowStart).toISOString(),
            end_time: new Date(windowEnd).toISOString(),
            statistic_ids: ids,
            period: "5minute",
            types: ["mean"],
          })
        : {};
      for (const id of ids) series.set(id, statisticsToSlots(answer?.[id], windowStart, REVIEW_SLOTS + 1));
    } catch (_err) {
      state = "error";
    }
    if (token !== this._reviewToken) return;
    this._review = { ...this._review, state, series };
    this._queueRender();
  }

  _reviewChart(room) {
    const texts = this._texts();
    const review = this._review;
    const length = REVIEW_SLOTS + 1;
    // The last slot is the live state, the statistics lag 5-10 minutes behind
    const seriesOf = (id) => {
      const copy = (review.series.get(id) ?? new Array(length).fill(null)).slice();
      copy[length - 1] = id ? stateNumber(this._hass, id) : null;
      return copy;
    };
    const current = seriesOf(review.source.current);
    const target = seriesOf(review.source.target);
    const valves = meanPerFrame(review.source.valves.map(seriesOf), length);
    const range = chartRange([current, target]);
    const toPercent = (value) => (isNumber(value) ? ((value - range.min) / (range.max - range.min)) * 100 : null);
    const step = Math.max(1, Math.ceil((range.max - range.min) / 4));
    const grid = [];
    for (let value = range.min; value <= range.max; value += step) {
      grid.push(`<div class="review-grid" style="bottom:${toPercent(value).toFixed(3)}%"><span>${value}°</span></div>`);
    }
    const language = String(this._hass.language ?? "en");
    const pad = (value) => String(value).padStart(2, "0");
    const ticks = axisTicks(
      review.windowStart,
      (date) => new Intl.DateTimeFormat(language, { weekday: "short" }).format(date).replace(".", ""),
      (date) => `${pad(date.getHours())}:00`,
      REVIEW_SLOTS,
      12
    );
    const slot = this._reviewCursor ?? length - 1;
    const read = [
      `<span><b>${escapeHtml(this._frameLabel(review.windowStart + slot * SLOT_MS))}</b></span>`,
      `<span>${escapeHtml(texts.actual)}: <b>${isNumber(current[slot]) ? `${formatComma(current[slot], 1, language)}°` : "–"}</b></span>`,
      `<span>${escapeHtml(texts.soll)}: <b>${isNumber(target[slot]) ? `${formatComma(target[slot], 1, language)}°` : "–"}</b></span>`,
    ];
    if (review.source.valves.length) {
      read.push(`<span>${escapeHtml(texts.valve)}: <b>${isNumber(valves[slot]) ? `${formatComma(valves[slot], 0, language)} %` : "–"}</b></span>`);
    }
    const messages = [];
    if (review.state === "error") messages.push(texts.historyMissing);
    else if (review.state === "loading") messages.push(texts.historyLoading);
    else if (!review.source.valves.length && room.outputs) messages.push(texts.valvesHint);
    const lines = (series) => areaPaths(series.map(toPercent)).line;
    const area = areaPaths(valves).fill;
    return `<section class="review-card" aria-label="${escapeHtml(texts.reviewTitle)}">
      <div class="review-read" role="status">${read.join("")}</div>
      ${messages.map((message) => `<div class="tl-message" role="status">${escapeHtml(message)}</div>`).join("")}
      <div class="review-chart" data-role="review">
        ${grid.join("")}
        <svg viewBox="0 0 ${REVIEW_SLOTS} 100" preserveAspectRatio="none" aria-hidden="true">
          ${area ? `<path class="review-valves" d="${area}"></path>` : ""}
          <path class="review-line review-target" d="${lines(target)}"></path>
          <path class="review-line review-current" d="${lines(current)}"></path>
        </svg>
        ${this._reviewCursor === null ? "" : `<div class="review-cursor" style="left:${((slot / REVIEW_SLOTS) * 100).toFixed(3)}%"></div>`}
      </div>
      <div class="review-axis">${ticks.map((tick) => `<span style="left:${tick.percent.toFixed(3)}%">${escapeHtml(tick.label)}</span>`).join("")}</div>
      <div class="tl-legend">
        <span><i class="legend-actual"></i>${escapeHtml(texts.legendActual)}</span>
        <span><i class="legend-target"></i>${escapeHtml(texts.legendTarget)}</span>
        ${review.source.valves.length ? `<span><i class="legend-valve"></i>${escapeHtml(texts.valve)}</span>` : ""}
      </div>
    </section>`;
  }

  /** The entity IDs of the time-lapse per room: valve series from the output sensors, else the mean. */
  _historySources(rooms) {
    const sources = new Map();
    for (const room of rooms) {
      let valves = [];
      let kind = null;
      if (room.outputSensors.length) {
        valves = room.outputSensors;
        kind = "output";
      } else if (room.sensors.valve) {
        valves = [room.sensors.valve];
        kind = "room";
      }
      sources.set(room.key, { current: room.sensors.current, target: room.sensors.target, valves, kind });
    }
    return sources;
  }

  /** Load the history once per visit; it stays in memory while the view is open. */
  async _loadHistory(rooms) {
    const token = (this._historyToken += 1);
    const now = Date.now();
    const slots = this._slots();
    const { slotMs, windowStart, windowEnd } = historyWindow(now, this._period);
    const sources = this._historySources(rooms);
    const ids = new Set();
    for (const source of sources.values()) {
      for (const id of [source.current, source.target, ...source.valves]) if (id) ids.add(id);
    }
    this._history = { state: "loading", loadedAt: now, windowStart, windowEnd, slotMs, sources, series: new Map() };
    this._frameIndex = this._slots();
    let state = "ready";
    const series = new Map();
    try {
      const answer = ids.size
        ? await this._hass.callWS({
            type: "recorder/statistics_during_period",
            start_time: new Date(windowStart).toISOString(),
            end_time: new Date(now).toISOString(),
            statistic_ids: [...ids],
            period: slotMs === HOUR_MS ? "hour" : "5minute",
            types: ["mean"],
          })
        : {};
      for (const id of ids) series.set(id, statisticsToSlots(answer?.[id], windowStart, slots + 1, slotMs));
    } catch (_err) {
      state = "error";
    }
    if (token !== this._historyToken || !this._history) return;
    this._history = { ...this._history, state, series };
    this._queueRender();
  }

  _valueAt(entityId, frame) {
    if (!entityId) return null;
    // The last frame is the live state, the statistics lag 5-10 minutes behind
    if (frame >= this._slots()) return stateNumber(this._hass, entityId);
    return this._history?.series.get(entityId)?.[frame] ?? null;
  }

  _togglePlayback() {
    if (this._playing) {
      this._stopPlayback();
      this._render();
      return;
    }
    const slots = this._slots();
    if (this._frameIndex >= slots) this._frameIndex = 0;
    this._playing = true;
    let last = performance.now();
    let position = this._frameIndex;
    const tick = (now) => {
      if (!this._playing) return;
      position += ((now - last) / PLAY_DURATION_MS) * slots;
      last = now;
      if (position >= slots) {
        this._frameIndex = this._slots();
        this._stopPlayback();
        this._render();
        return;
      }
      if (Math.floor(position) !== this._frameIndex) {
        this._frameIndex = Math.floor(position);
        this._render();
      }
      this._playFrame = requestAnimationFrame(tick);
    };
    this._playFrame = requestAnimationFrame(tick);
    this._render();
  }

  _stopPlayback() {
    this._playing = false;
    if (this._playFrame !== null) cancelAnimationFrame(this._playFrame);
    this._playFrame = null;
  }

  _setFrame(frame) {
    this._frameIndex = Math.min(this._slots(), Math.max(0, frame));
    this._render();
  }

  _scrubTo(event, element) {
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0) return;
    this._setFrame(Math.round(((event.clientX - rect.left) / rect.width) * this._slots()));
  }

  _frameLabel(time) {
    const language = String(this._hass.language ?? "en");
    const date = new Date(time);
    const weekday = new Intl.DateTimeFormat(language, { weekday: "short" }).format(date).replace(".", "");
    const pad = (value) => String(value).padStart(2, "0");
    const clock = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
    return language.toLowerCase().startsWith("de")
      ? `${weekday} ${pad(date.getDate())}.${pad(date.getMonth() + 1)}. ${clock}`
      : `${weekday} ${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${clock}`;
  }

  _renderTimelapse(floors) {
    const texts = this._texts();
    const rooms = floors.flatMap((floor) => floor.rooms);
    if (!this._history) this._loadHistory(rooms);
    const history = this._history;
    const frame = this._frameIndex;
    const slots = this._slots();
    const percent = (frame / slots) * 100;
    // The last frame is the live state, also when the window ends on the last full hour
    const time = frame >= slots ? history.loadedAt : history.windowStart + frame * history.slotMs;
    const roomMeans = [...history.sources.values()]
      .filter((source) => source.valves.length)
      .map((source) => meanPerFrame(source.valves.map((id) => this._valveSeries(id)), slots + 1));
    const area = areaPaths(meanPerFrame(roomMeans, slots + 1));
    const kinds = [...history.sources.values()].map((source) => source.kind).filter(Boolean);
    const hasValveData = kinds.length > 0;
    const anyOutputs = rooms.some((room) => room.outputs);
    const language = String(this._hass.language ?? "en");
    const pad = (value) => String(value).padStart(2, "0");
    const ticks = axisTicks(
      history.windowStart,
      (date) => new Intl.DateTimeFormat(language, { weekday: "short" }).format(date).replace(".", ""),
      (date) => `${pad(date.getHours())}:00`,
      slots,
      periodAxisStep(this._period),
      history.slotMs
    );
    const messages = [];
    if (history.state === "error") messages.push(texts.historyMissing);
    else if (history.state === "loading") messages.push(texts.historyLoading);
    else if (!hasValveData && anyOutputs) messages.push(texts.valvesHint);
    if (history.slotMs === HOUR_MS) messages.push(texts.periodHourly);
    const legendValves = hasValveData
      ? `<span><i class="legend-valve"></i>${escapeHtml(kinds.every((kind) => kind === "output") ? texts.legendValvesOutput : texts.legendValvesRoom)}</span>
        <span><i class="legend-heating"></i>${escapeHtml(texts.legendHeating)}</span>
        <span><i class="legend-cooling"></i>${escapeHtml(texts.legendCooling)}</span>`
      : "";
    const grid = floors
      .map((floor) => `<div class="tl-floor-label">${escapeHtml(floor.name || texts.floorFallback)}</div>
        <div class="tl-grid">${floor.rooms.map((room) => this._timelapseCard(room, frame)).join("")}</div>`)
      .join("");
    return `<div class="page-timelapse">
      <div class="tl-head">
        <div>
          <h1 class="tl-title">${escapeHtml(texts.timelapse)}</h1>
          <div class="tl-subtitle">${escapeHtml(texts.timelapseSubtitle(rooms.length))}</div>
        </div>
        <div class="tl-period">
          <label for="tl-period">${escapeHtml(texts.period)}: <b class="tl-period-value">${escapeHtml(texts.periods[this._shownPeriod()])}</b></label>
          <input id="tl-period" type="range" min="0" max="${PERIOD_HOURS.length - 1}" step="1" value="${PERIOD_HOURS.indexOf(this._shownPeriod())}" data-field="period"
            aria-valuetext="${escapeHtml(texts.periods[this._shownPeriod()])}">
          <div class="tl-period-ends" aria-hidden="true"><span>${escapeHtml(texts.periods[PERIOD_HOURS[0]])}</span><span>${escapeHtml(texts.periods[PERIOD_HOURS[PERIOD_HOURS.length - 1]])}</span></div>
        </div>
      </div>
      <div class="tl-sticky"><div class="player">
        <button type="button" class="play-button" data-action="play" aria-label="${escapeHtml(this._playing ? texts.pause : texts.play)}">${icon(this._playing ? "pause" : "play")}</button>
        <div class="player-time">${escapeHtml(this._frameLabel(time))}</div>
        <div class="player-chart">
          ${area.fill ? `<div class="tl-area"><svg viewBox="0 0 ${slots} 100" preserveAspectRatio="none" aria-hidden="true"><path d="${area.fill}"></path><path class="tl-area-line" d="${area.line}"></path></svg></div>` : ""}
          <div class="tl-progress" data-role="scrub" role="slider" tabindex="0" aria-label="${escapeHtml(texts.position)}"
            aria-valuemin="0" aria-valuemax="${slots}" aria-valuenow="${frame}" aria-valuetext="${escapeHtml(this._frameLabel(time))}">
            <div class="tl-progress-fill" style="width:${percent.toFixed(3)}%"></div>
            <div class="tl-progress-handle" style="left:${percent.toFixed(3)}%"></div>
          </div>
          <div class="tl-axis">${ticks.map((tick) => `<span style="left:${tick.percent.toFixed(3)}%">${escapeHtml(tick.label)}</span>`).join("")}</div>
        </div>
      </div></div>
      <div class="tl-legend">
        <span><i class="legend-actual"></i>${escapeHtml(texts.legendActual)}</span>
        <span><i class="legend-target"></i>${escapeHtml(texts.legendTarget)}</span>
        ${legendValves}
      </div>
      ${messages.map((message) => `<div class="tl-message" role="status">${escapeHtml(message)}</div>`).join("")}
      ${grid}
    </div>`;
  }

  _valveSeries(entityId) {
    const series = this._history?.series.get(entityId) ?? new Array(this._slots() + 1).fill(null);
    const live = stateNumber(this._hass, entityId);
    const copy = series.slice();
    copy[this._slots()] = live;
    return copy;
  }

  _timelapseCard(room, frame) {
    const source = this._history?.sources.get(room.key);
    const current = this._valueAt(source?.current, frame);
    const target = this._valueAt(source?.target, frame);
    const language = this._hass.language;
    const fill = isNumber(current) ? scalePercent(current) : null;
    const bar = [
      `<div class="tl-bar"></div>`,
      fill !== null && fill > 0 ? `<div class="tl-bar-fill" style="width:${fill.toFixed(3)}%"></div>` : "",
      isNumber(target) ? `<div class="tl-bar-soll" style="left:${scalePercent(target).toFixed(3)}%"></div>` : "",
      fill !== null
        ? `<div class="tl-bar-value${fill < 6 ? " at-start" : ""}" style="left:${fill < 6 ? 0 : fill.toFixed(3)}%">${formatComma(current, 1, language)}°</div>`
        : "",
    ].join("");
    const valves = (source?.valves ?? [])
      .map((id) => {
        const value = this._valueAt(id, frame);
        if (!isNumber(value)) return `<div class="tl-valve"></div>`;
        const height = Math.min(100, Math.max(0, value));
        return `<div class="tl-valve" title="${formatComma(value, 0, language)} %"><div class="tl-valve-fill" style="height:${height.toFixed(1)}%"></div></div>`;
      })
      .join("");
    const cooling = coolingFrames(this._period);
    const activity = roomActivity(
      (source?.valves ?? []).map((id) => this._valueAt(id, frame)),
      current,
      frame >= cooling ? this._valueAt(source?.current, frame - cooling) : null
    );
    return `<article class="tl-card${activity ? ` is-${activity}` : ""}">
      <div class="tl-card-main">
        <button type="button" class="tl-card-name tl-card-open" data-action="open-room" data-room="${escapeHtml(room.climateId)}" title="${escapeHtml(this._texts().reviewOpen)}">${escapeHtml(room.name)}</button>
        ${bar}
      </div>
      ${valves ? `<div class="tl-valves">${valves}</div>` : ""}
    </article>`;
  }

  /** Escape cancels open confirmations and adjustments, wherever the focus is. */
  _onGlobalKey(event) {
    if (event.key !== "Escape") return;
    if (this._schedule) {
      this._closeSchedule();
      return;
    }
    const open = [...this._write].filter(([, state]) => state.phase === "confirm" || state.phase === "drag");
    if (!open.length) return;
    this._cancelDrag();
    for (const [entityId] of open) this._dispatchWrite(entityId, { type: "cancel" });
    this._render();
  }

  _onKeyDown(event) {
    if (!(event.target instanceof Element)) return;
    if (event.target.closest('[data-role="scrub"]')) {
      // A page is a 24th of the period: an hour of a day, ten hours of ten days
      const page = Math.max(1, Math.round(this._slots() / 24));
      const steps = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, PageUp: page, PageDown: -page };
      if (event.key in steps) {
        event.preventDefault();
        this._stopPlayback();
        this._setFrame(this._frameIndex + steps[event.key]);
      }
      return;
    }
    const handle = event.target.closest('[data-role="handle"]');
    if (!handle || handle.getAttribute("aria-disabled") === "true") return;
    const entityId = handle.closest(".slider").dataset.room;
    const steps = { ArrowRight: TEMP_STEP, ArrowUp: TEMP_STEP, ArrowLeft: -TEMP_STEP, ArrowDown: -TEMP_STEP };
    if (event.key in steps) {
      event.preventDefault();
      this._dispatchWrite(entityId, { type: "step", delta: steps[event.key] });
      this._render();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      const room = this._roomOf(entityId);
      const context = room && this._writeContext(room);
      if (context) {
        const value = clampToStep(event.key === "Home" ? context.min : context.max, context.min, context.max);
        this._dispatchWrite(entityId, { type: "drag", value });
        this._render();
      }
    } else if (event.key === "Enter" && !event.repeat) {
      // Enter only opens the confirmation
      event.preventDefault();
      this._dispatchWrite(entityId, { type: "release" });
      this._render();
      this._revealConfirm(entityId);
    }
  }

  _onPointerDown(event) {
    if (!(event.target instanceof Element)) return;
    const scrub = event.target.closest('[data-role="scrub"]');
    if (scrub && event.button === 0) {
      event.preventDefault();
      this._stopPlayback();
      scrub.setPointerCapture?.(event.pointerId);
      this._scrubPointer = event.pointerId;
      this._scrubTo(event, scrub);
      return;
    }
    const handle = event.target.closest('[data-role="handle"]');
    if (!handle || handle.getAttribute("aria-disabled") === "true" || event.button !== 0) return;
    const slider = handle.closest(".slider");
    const room = this._roomOf(slider.dataset.room);
    const context = room && this._writeContext(room);
    if (!context?.allowed || !context.available || context.max <= context.min) return;
    event.preventDefault();
    handle.focus();
    handle.setPointerCapture?.(event.pointerId);
    const range = { min: context.min, max: context.max };
    const shown = Number(handle.getAttribute("aria-valuenow"));
    this._drag = {
      entityId: room.climateId, pointerId: event.pointerId, slider, handle, range,
      startX: event.clientX, startRatio: ratioFromValue(shown, range), moved: false,
    };
    slider.classList.add("is-dragging");
  }

  _reviewAt(event) {
    const chart = event.target instanceof Element ? event.target.closest('[data-role="review"]') : null;
    if (!chart) return false;
    const rect = chart.getBoundingClientRect();
    if (rect.width <= 0) return true;
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    this._reviewCursor = Math.round(ratio * REVIEW_SLOTS);
    this._queueRender();
    return true;
  }

  _onPointerOut(event) {
    const leaving = event.target instanceof Element && event.target.closest('[data-role="review"]');
    const inside = event.relatedTarget instanceof Element && event.relatedTarget.closest('[data-role="review"]');
    if (!leaving || inside) return;
    this._reviewCursor = null;
    this._queueRender();
  }

  _onPointerMove(event) {
    if (this._reviewAt(event)) return;
    if (this._scrubPointer === event.pointerId) {
      this._scrubTo(event, this.shadowRoot.querySelector('[data-role="scrub"]'));
      return;
    }
    if (this._drag?.pointerId === event.pointerId) this._moveDrag(event);
  }

  _moveDrag(event) {
    const { slider, handle, range, entityId, startX, startRatio } = this._drag;
    const deltaX = event.clientX - startX;
    if (!this._drag.moved && Math.abs(deltaX) < DRAG_THRESHOLD_PX) return;
    this._drag.moved = true;
    const usable = slider.getBoundingClientRect().width - 26;
    if (usable <= 0) return;
    const value = dragValue(startRatio, deltaX, usable, range);
    this._dispatchWrite(entityId, { type: "drag", value });
    // Only the slider and the target value are updated while dragging, nothing else renders
    const ratio = ratioFromValue(value, range).toFixed(4);
    handle.style.left = `calc((100% - 26px) * ${ratio})`;
    handle.setAttribute("aria-valuenow", String(value));
    handle.setAttribute("aria-valuetext", degrees(value));
    slider.querySelector(".slider-fill").style.width = `calc(13px + (100% - 26px) * ${ratio})`;
    const target = slider.closest(".room-card").querySelector(".card-target-value");
    if (target) target.innerHTML = `<span class="is-editing">${degrees(value)}</span>`;
  }

  _onPointerUp(event) {
    if (this._scrubPointer === event.pointerId) {
      this._scrubPointer = null;
      return;
    }
    if (this._drag?.pointerId !== event.pointerId) return;
    const { entityId, moved } = this._drag;
    this._cancelDrag();
    // Releasing only opens the confirmation, and a click without movement not even that
    if (moved) this._dispatchWrite(entityId, { type: "release" });
    this._render();
    if (moved) this._revealConfirm(entityId);
  }

  /** On a phone the buttons of the confirmation can open below the visible area. */
  _revealConfirm(entityId) {
    const button = [...this.shadowRoot.querySelectorAll(".confirm-yes")].find((item) => item.dataset.room === entityId);
    button?.closest(".confirm").scrollIntoView({ block: "nearest" });
  }

  _onPointerCancel(event) {
    if (this._scrubPointer === event.pointerId) {
      this._scrubPointer = null;
      return;
    }
    if (this._drag?.pointerId !== event.pointerId) return;
    const { entityId, moved } = this._drag;
    this._cancelDrag();
    if (moved) this._dispatchWrite(entityId, { type: "cancel" });
    this._render();
  }

  _cancelDrag() {
    if (!this._drag) return;
    this._drag.slider.classList.remove("is-dragging");
    this._drag = null;
  }
}

if (globalThis.customElements && !customElements.get("controme-panel")) {
  customElements.define("controme-panel", ContromePanel);
}
