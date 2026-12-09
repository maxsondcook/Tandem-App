/** Spoken cues from a leg that already has steps ({text, maneuver, meters}) and a path. */

const WARN_M = 60;
const NOW_M = 15;
const BLOCK_M = 100;
const OFF_M = 50;
const OFF_MS = 4000;
const ARRIVE_M = 20;
const ACCURACY_M = 50;
const TENTH_MILE = 160.934;

const LEFT = new Set([
  "TURN_LEFT", "TURN_SHARP_LEFT", "TURN_SLIGHT_LEFT", "UTURN_LEFT",
  "FORK_LEFT", "RAMP_LEFT", "ROUNDABOUT_LEFT",
]);
const RIGHT = new Set([
  "TURN_RIGHT", "TURN_SHARP_RIGHT", "TURN_SLIGHT_RIGHT", "UTURN_RIGHT",
  "FORK_RIGHT", "RAMP_RIGHT", "ROUNDABOUT_RIGHT",
]);

const rad = (d) => (d * Math.PI) / 180;

function meters(a, b) {
  const h = Math.sin(rad(b[0] - a[0]) / 2) ** 2
    + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(rad(b[1] - a[1]) / 2) ** 2;
  return 2 * 6371000 * Math.asin(Math.sqrt(h));
}

export function spokenDistance(m) {
  if (!(m > 0)) return "10 feet";
  if (m < TENTH_MILE) {
    const ft = Math.max(10, Math.round((m * 3.281) / 10) * 10);
    return `${ft} feet`;
  }
  const miles = m / 1609.34;
  const rounded = Math.round(miles * 10) / 10;
  if (rounded === 1) return "1 mile";
  return `${rounded} miles`;
}

function turnOf(step) {
  const maneuver = step?.maneuver || "";
  if (LEFT.has(maneuver)) return "left";
  if (RIGHT.has(maneuver)) return "right";
  if (maneuver) return "";
  const text = step?.text || "";
  if (/\b(?:turn|sharp|slight|fork|keep)\s+left\b|\bu-?turn left\b/i.test(text)) return "left";
  if (/\b(?:turn|sharp|slight|fork|keep)\s+right\b|\bu-?turn right\b/i.test(text)) return "right";
  return "";
}

function streetOf(text) {
  const match = String(text || "").match(/\b(?:onto|on)\s+(.+?)[.\s]*$/i);
  if (!match) return "";
  const street = match[1].replace(/[.]+$/, "").trim();
  if (!street || street.length > 80) return "";
  if (/-?\d+\.\d+\s*,\s*-?\d+\.\d+/.test(street)) return "";
  return street;
}

function cleanInstruction(text) {
  const t = String(text || "").replace(/\s+/g, " ").trim();
  if (!t || t.length > 140) return "";
  if (/-?\d+\.\d+\s*,\s*-?\d+\.\d+/.test(t)) return "";
  return /[.!?]$/.test(t) ? t : `${t}.`;
}

function prepareLeg(leg) {
  const pts = Array.isArray(leg?.path) ? leg.path : [];
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + meters(pts[i - 1], pts[i]));
  const total = Math.max(cum[cum.length - 1] || 0, 1);
  const raw = Array.isArray(leg?.steps) ? leg.steps : [];
  const stepSum = raw.reduce((sum, t) => sum + (Number(t.meters) || 0), 0) || total;
  let acc = 0;
  const steps = raw.map((t, i) => {
    const startAt = (acc * total) / stepSum;
    acc += Number(t.meters) || 0;
    const endAt = (acc * total) / stepSum;
    return { ...t, i, startAt, endAt };
  });
  if (steps.length) steps[steps.length - 1].endAt = total;
  return { pts, cum, total, steps };
}

function closest(a, b, p) {
  const lonScale = 111320 * Math.cos(rad((a[0] + b[0]) / 2));
  const latScale = 111320;
  const bx = (b[1] - a[1]) * lonScale;
  const by = (b[0] - a[0]) * latScale;
  const px = (p[1] - a[1]) * lonScale;
  const py = (p[0] - a[0]) * latScale;
  const len2 = bx * bx + by * by || 1e-9;
  const t = Math.max(0, Math.min(1, (px * bx + py * by) / len2));
  const point = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  return { t, dist: meters(p, point) };
}

function project(prep, p) {
  const { pts, cum } = prep;
  if (!pts.length) return { dist: Infinity, along: 0 };
  if (pts.length === 1) return { dist: meters(p, pts[0]), along: 0 };
  let best = { dist: Infinity, along: 0 };
  for (let i = 1; i < pts.length; i++) {
    const hit = closest(pts[i - 1], pts[i], p);
    if (hit.dist < best.dist) {
      best = { dist: hit.dist, along: cum[i - 1] + hit.t * (cum[i] - cum[i - 1]) };
    }
  }
  return best;
}

function continueLine(step) {
  const street = streetOf(step.text);
  const dist = spokenDistance(step.endAt - step.startAt);
  return street ? `Continue on ${street} for ${dist}.` : `Continue for ${dist}.`;
}

function approachLine(guide, step, dist) {
  const side = turnOf(step);
  const street = streetOf(step.text);
  let msg = `In ${spokenDistance(dist)}, turn ${side}`;
  if (street) msg += ` onto ${street}`;
  msg += ".";
  const after = guide.prepared.steps[step.i + 1];
  const gap = after ? after.startAt - step.startAt : Infinity;
  if (after && turnOf(after) && gap > 0 && gap < BLOCK_M) {
    const nextStreet = streetOf(after.text);
    msg += ` Then turn ${turnOf(after)}`;
    if (nextStreet) msg += ` onto ${nextStreet}`;
    msg += ".";
  }
  return msg;
}

function firstCue(guide) {
  const step = guide.prepared.steps[0];
  if (!step) return "";
  const side = turnOf(step);
  if (side) {
    const dist = Math.max(0, step.startAt);
    if (dist <= NOW_M) {
      guide.flags[`${step.i}:now`] = true;
      guide.flags[`${step.i}:warn`] = true;
      return `Turn ${side} now.`;
    }
    if (dist <= WARN_M) guide.flags[`${step.i}:warn`] = true;
    return approachLine(guide, step, Math.max(dist, 10));
  }
  const upcoming = guide.prepared.steps[1];
  if (upcoming && turnOf(upcoming) && upcoming.startAt <= WARN_M) {
    if (upcoming.startAt <= NOW_M) {
      guide.flags[`${upcoming.i}:now`] = true;
      guide.flags[`${upcoming.i}:warn`] = true;
      return `Turn ${turnOf(upcoming)} now.`;
    }
    guide.flags[`${upcoming.i}:warn`] = true;
    return approachLine(guide, upcoming, Math.max(upcoming.startAt, 10));
  }
  const len = step.endAt - step.startAt;
  if (len >= TENTH_MILE) {
    guide.flags[`${step.i}:straight`] = true;
    return continueLine(step);
  }
  return cleanInstruction(step.text);
}

export function createGuide(leg, dock) {
  const lat = Number(dock?.lat);
  const lon = Number(dock?.lon);
  return {
    prepared: prepareLeg(leg),
    index: 0,
    flags: {},
    onPath: false,
    offSince: 0,
    offSaid: false,
    arrived: false,
    started: false,
    smooth: null,
    t: 0,
    last: "",
    dockName: dock?.name ? String(dock.name) : "your destination",
    dock: Number.isFinite(lat) && Number.isFinite(lon) ? [lat, lon] : null,
  };
}

function prefixed(guide, prefix) {
  const cue = firstCue(guide);
  const line = cue ? `${prefix} ${guide.dockName}. ${cue}` : `${prefix} ${guide.dockName}.`;
  guide.started = true;
  guide.last = line;
  return line;
}

export function routeStartLine(guide) {
  if (!guide || guide.started) return "";
  return prefixed(guide, "Starting route to");
}

export function routeRerouteLine(guide) {
  if (!guide) return "";
  guide.index = 0;
  guide.flags = {};
  guide.offSince = 0;
  guide.offSaid = false;
  guide.arrived = false;
  guide.onPath = false;
  guide.smooth = null;
  guide.started = false;
  return prefixed(guide, "Rerouting to");
}

function remember(guide, line) {
  guide.last = line;
  return line;
}

function cueUpcoming(guide, along) {
  const steps = guide.prepared.steps;
  const cur = steps[guide.index];
  const upcoming = steps[guide.index + 1];
  if (!cur || !upcoming || !turnOf(upcoming)) return "";
  const remain = upcoming.startAt - along;
  if (remain <= NOW_M && !guide.flags[`${upcoming.i}:now`]) {
    guide.flags[`${upcoming.i}:now`] = true;
    guide.flags[`${upcoming.i}:warn`] = true;
    return `Turn ${turnOf(upcoming)} now.`;
  }
  if (remain <= WARN_M && !guide.flags[`${upcoming.i}:warn`]) {
    guide.flags[`${upcoming.i}:warn`] = true;
    return approachLine(guide, upcoming, Math.max(remain, 10));
  }
  return "";
}

function announce(guide, along) {
  const steps = guide.prepared.steps;
  if (!steps.length) return "";
  const cur = steps[guide.index];
  if (!cur) return "";
  const curLen = cur.endAt - cur.startAt;
  if (curLen >= TENTH_MILE && along - cur.startAt < 45 && !guide.flags[`${cur.i}:straight`]) {
    guide.flags[`${cur.i}:straight`] = true;
    return remember(guide, continueLine(cur));
  }
  const spoken = cueUpcoming(guide, along);
  let guard = 0;
  while (guide.index < steps.length - 1 && along >= steps[guide.index].endAt - 4 && guard < 6) {
    guide.index += 1;
    guard += 1;
    const entered = steps[guide.index];
    const len = entered.endAt - entered.startAt;
    if (!spoken && len >= TENTH_MILE && !guide.flags[`${entered.i}:straight`]) {
      guide.flags[`${entered.i}:straight`] = true;
      return remember(guide, continueLine(entered));
    }
  }
  return spoken ? remember(guide, spoken) : "";
}

export function notePosition(guide, lat, lon, opts = {}) {
  if (!guide || guide.arrived) return {};
  const trusted = opts.trusted === true;
  const now = opts.now || Date.now();
  const accuracy = opts.accuracy;
  if (!trusted && typeof accuracy === "number" && accuracy > ACCURACY_M) return {};

  const raw = [lat, lon];
  const prep = guide.prepared;
  if (!prep.pts.length) return {};
  if (!trusted && !guide.onPath && project(prep, raw).dist > OFF_M) return {};
  if (!trusted && guide.smooth) {
    const dt = Math.max(1, (now - (guide.t || now)) / 1000);
    if (meters(guide.smooth, raw) > 25 + dt * 12) return {};
  }
  guide.t = now;
  guide.smooth = !guide.smooth || trusted
    ? raw
    : [guide.smooth[0] * 0.7 + lat * 0.3, guide.smooth[1] * 0.7 + lon * 0.3];

  if (guide.dock && meters(guide.smooth, guide.dock) <= ARRIVE_M) {
    guide.arrived = true;
    return { say: remember(guide, `You have arrived at ${guide.dockName}.`), arrived: true, heard: true, near: true };
  }

  const proj = project(prep, guide.smooth);
  if (proj.dist < 35) guide.onPath = true;

  let offRoute = false;
  if ((trusted || guide.onPath) && proj.dist > OFF_M) {
    if (!guide.offSince) guide.offSince = now;
    else if (!guide.offSaid && now - guide.offSince >= OFF_MS) {
      guide.offSaid = true;
      offRoute = true;
    }
  } else if (proj.dist <= OFF_M) {
    guide.offSince = 0;
    guide.offSaid = false;
  }

  const near = proj.dist < 80;
  if (offRoute) return { say: remember(guide, "Off route. Recalculating."), offRoute: true, heard: true, near };
  const say = announce(guide, proj.along);
  return { say: say || "", heard: true, near };
}
