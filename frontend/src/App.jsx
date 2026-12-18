import { useEffect, useRef, useState } from "react";
import {
  ArrowRight, ArrowUpDown, Bike, Check, ChevronDown, CircleDollarSign, Clock3, CloudSun, CornerDownRight, ExternalLink,
  Flag, Footprints, House, Info, LoaderCircle, LocateFixed, Lock, LockOpen, MapPin, MapPinOff, Mic, Navigation2, Plus, RefreshCw,
  Repeat2, Send, Share2, SlidersHorizontal, SquareParking, Trash2, TrendingDown, TriangleAlert, Umbrella, Volume2, VolumeX,
  Wrench, X,
} from "lucide-react";
import { drawRoute, mapAvailable, mapReady, moveTracker, refreshMapTheme, removeTracker } from "./map.js";
import { listenForThemeShortcut } from "./theme.js";
import { BrandMark, ChanceRing, humanAge, Intro, JourneyBar, ManeuverIcon, PlanSkeleton, Time } from "./ui.jsx";
import { applyTranscript, recognitionConstructor, speak, speechRecognitionSupported } from "./speech.js";
import {
  atClock, endBody, endPick, LeaveWhen, loadTrips, SaveTrip, storableEnd, storeTrips, touched, TripsRow, withTrip,
} from "./trips.jsx";
import { createGuide, notePosition, routeRerouteLine, routeStartLine } from "./guidance.js";
import { createShare, endShare, loadShare, offerLink, routeUpdate, sendPosition, shareUrl } from "./share.js";

const clock = (minutesFromNow) =>
  new Date(Date.now() + minutesFromNow * 60000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const mins = (m) => `${Math.max(1, Math.round(m))} min`;
const distance = (m) => (m >= 160 ? `${(m / 1609.34).toFixed(1)} mi` : `${Math.max(10, Math.round(m * 3.281 / 10) * 10)} ft`);

const rad = (d) => (d * Math.PI) / 180;
function meters(a, b) {
  const h = Math.sin(rad(b[0] - a[0]) / 2) ** 2
    + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(rad(b[1] - a[1]) / 2) ** 2;
  return 2 * 6371000 * Math.asin(Math.sqrt(h));
}
function bearing(a, b) {
  const y = Math.sin(rad(b[1] - a[1])) * Math.cos(rad(b[0]));
  const x = Math.cos(rad(a[0])) * Math.sin(rad(b[0]))
    - Math.sin(rad(a[0])) * Math.cos(rad(b[0])) * Math.cos(rad(b[1] - a[1]));
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

async function post(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

// "Was it there?": one answer, next to the % the app showed (app/checkins.py). Fire and forget: a rider is
// never held up or shown an error because a check-in didn't save.
function checkIn(answer) {
  fetch("/api/checkin", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(answer),
  }).catch(() => {});
}

// The answer for the dock the rider is at, from the trip: its %, and how far ahead the % was for.
function dockAnswer(t, kind, outcome, simulated) {
  const start = t.plan.start_dock;
  const shown = kind === "pick" ? start.chance_bike : t.end.chance_open;
  const ahead = kind === "pick" ? start.walk_minutes : start.walk_minutes + t.end.bike_minutes;
  return {
    kind,
    outcome,
    simulated,
    station_id: kind === "pick" ? start.station_id : t.end.station_id,
    shown_pct: shown ?? null,
    minutes_ahead: ahead == null ? null : Math.min(240, Math.max(0, ahead)),
  };
}

function loadAudio() {
  try {
    const saved = localStorage.getItem("tandem-audio");
    if (saved === "0") return false;
    if (saved === "1") return true;
  } catch { /* private mode or blocked storage */ }
  return true;
}

function newSession() {
  return crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2);
}

// Route options (docs/prd-route-options.md): saved on this device only, sent with every route request.
const OPTIONS_KEY = "tandem.routeOptions";
const DEFAULT_OPTIONS = { avoid_cobblestone: true, prefer: "fastest" };

function loadOptions() {
  try {
    const o = JSON.parse(localStorage.getItem(OPTIONS_KEY) || "null");
    if (o && typeof o.avoid_cobblestone === "boolean" && ["fastest", "safer"].includes(o.prefer)) return o;
  } catch { /* unreadable or blocked: defaults */ }
  return DEFAULT_OPTIONS;
}

function saveOptions(o) {
  try { localStorage.setItem(OPTIONS_KEY, JSON.stringify(o)); } catch { /* blocked: this visit only */ }
}

// Citi Bike or My bike: remembered on this device, like the route options. My bike plans one bike leg
// door to door (POST /api/own-bike): no docks, no odds, the same route options and directions.
const MODE_KEY = "tandem.rideMode";
const RIDE_MODES = [["citibike", "Citi Bike"], ["own", "My bike"]];

function loadMode() {
  try { if (localStorage.getItem(MODE_KEY) === "own") return "own"; } catch { /* blocked: default */ }
  return "citibike";
}

function saveMode(m) {
  try { localStorage.setItem(MODE_KEY, m); } catch { /* blocked: this visit only */ }
}

const isOwn = (p) => p?.mode === "own_bike";

// My bike: where the ride ends (the bike parking, or the door when there is none), in the shape the spoken
// guide and the share link take for a dock.
const ownPark = (p) => p.parking?.chosen || null;
const ownEnd = (p) => ownPark(p)
  || { name: p.destination?.label || "your destination", lat: p.destination?.lat, lon: p.destination?.lon };
const ownDots = (p, origin) => [
  [origin || p.origin, "start", "Start"],
  ...(ownPark(p) ? [[ownPark(p), "drop", `Park: ${ownPark(p).name}`]] : []),
  [p.destination, "dest", "Destination"],
];
const arrivedLabel = (p) => `You've arrived at ${p.destination?.label || "your destination"}`;
// The legs of a My bike route, ready to navigate: ride to the parking (lock up), then walk.
const ownLegs = (p, route = p.route) => route.map((leg, k) => prepLeg(
  leg,
  k === route.length - 1 ? arrivedLabel(p) : `Lock your bike: ${ownPark(p)?.name || "bike parking"}`,
));

// The 3 nearest bike parking spots on a My bike plan: the chosen one first in the route, the others a tap away.
function ParkingPicker({ parking, destName, loadingId, onPick }) {
  if (!parking) return null;
  if (!parking.options?.length) {
    return (
      <p id="no-parking" className="park-none">
        No public bike parking within {parking.searched_meters} m of {destName}. The route goes to the door.
      </p>
    );
  }
  return (
    <div id="parking-picker" role="radiogroup" aria-label="Where to lock your bike">
      {parking.options.map((s, k) => {
        const chosen = s.id === parking.chosen?.id;
        return (
          <button
            type="button"
            key={s.id}
            role="radio"
            aria-checked={chosen}
            className={`dock park-option${chosen ? " chosen" : ""}`}
            disabled={loadingId != null}
            onClick={() => !chosen && onPick(s)}
          >
            <span className="dock-radio"><Check size={12} strokeWidth={3.2} aria-hidden="true" /></span>
            <span className="dock-main">
              <span className="dock-name">
                {s.name}
                {k === 0 ? <span className="badge">Nearest</span> : null}
              </span>
              <span className="dock-sub">
                {loadingId === s.id ? "Loading route…" : `${s.meters_to_destination} m from ${destName}`}
              </span>
            </span>
          </button>
        );
      })}
    </div>
  );
}

// The friend's page never gets the start address (app/share.py). A Citi Bike share leaves out the first
// walk; a My bike ride starts at the door, so the line shown to the friend skips its first 150 m.
const SHARE_HIDE_START_M = 150;

function hideStart(legs) {
  if (!legs?.length) return legs;
  const [first, ...rest] = legs;
  const pts = first.path || [];
  let k = 1;
  for (let acc = 0; k < pts.length - 1; k++) {
    acc += meters(pts[k - 1], pts[k]);
    if (acc >= SHARE_HIDE_START_M) break;
  }
  return [{ ...first, path: pts.length > 2 ? pts.slice(k) : pts.slice(-1) }, ...rest];
}

function RideMode({ value, onChange, disabled }) {
  return (
    <div id="ride-mode" className="leave-row">
      <Bike size={16} aria-hidden="true" />
      <span className="leave-label" id="ride-mode-label">Ride</span>
      <div className="segmented leave-choices" role="radiogroup" aria-labelledby="ride-mode-label">
        {RIDE_MODES.map(([k, label]) => (
          <button
            type="button"
            key={k}
            id={`mode-${k}`}
            role="radio"
            aria-checked={value === k}
            className={value === k ? "chosen" : undefined}
            disabled={disabled}
            onClick={() => value !== k && onChange(k)}
          >
            {label}
          </button>
        ))}
      </div>
    </div>
  );
}

// A saved destination stays on this device. Keep the resolved place/coordinates with its label so
// "To home" does not have to geocode the address again.
const HOME_KEY = "tandem.home";

function loadHome() {
  try {
    const home = JSON.parse(localStorage.getItem(HOME_KEY) || "null");
    if (home?.v === 1 && typeof home.label === "string" && home.label.trim()) return home;
  } catch { /* unreadable or blocked: start without a saved home */ }
  return null;
}

function saveHome(home) {
  try {
    localStorage.setItem(HOME_KEY, JSON.stringify(home));
    return true;
  } catch {
    return false;
  }
}

const PLACES_KEY = "tandem.savedPlaces";

function loadPlaces() {
  try {
    const places = JSON.parse(localStorage.getItem(PLACES_KEY) || "[]");
    if (!Array.isArray(places)) return [];
    return places.filter((place) =>
      typeof place?.id === "string"
      && typeof place.label === "string"
      && place.label.trim()
      && typeof place.address === "string"
      && place.address.trim());
  } catch {
    return [];
  }
}

function savePlaces(places) {
  try {
    localStorage.setItem(PLACES_KEY, JSON.stringify(places));
    return true;
  } catch {
    return false;
  }
}

const optionsSummary = (o) =>
  `${o.avoid_cobblestone ? "Avoids cobblestone" : "Cobblestone allowed"} · ${o.prefer === "safer" ? "Safer roads" : "Fastest"}`;

// A row in the search card: the current settings at a glance, opening to a switch and a two-way choice.
function RouteOptions({ value, onChange, locked }) {
  const [open, setOpen] = useState(false);
  return (
    <div id="route-options" className={open ? "open" : undefined}>
      <button type="button" id="ro-toggle" aria-expanded={open} aria-controls="ro-panel" onClick={() => setOpen(!open)}>
        <SlidersHorizontal size={16} aria-hidden="true" />
        <span className="ro-label">Route options</span>
        <span id="ro-summary">{optionsSummary(value)}</span>
        <ChevronDown size={16} className="ro-chevron" aria-hidden="true" />
      </button>
      {open ? (
        <div id="ro-panel">
          <label className="ro-row" htmlFor="ro-cobble">
            <span className="ro-row-title">Avoid cobblestone</span>
            <span className="switch">
              <input
                type="checkbox"
                role="switch"
                id="ro-cobble"
                checked={value.avoid_cobblestone}
                disabled={locked}
                onChange={(e) => onChange({ ...value, avoid_cobblestone: e.target.checked })}
              />
              <span className="switch-track" aria-hidden="true"><span className="switch-thumb" /></span>
            </span>
          </label>
          <div className="ro-row">
            <span className="ro-row-title" id="ro-route-label">Route</span>
            <div className="segmented" role="radiogroup" aria-labelledby="ro-route-label">
              {[["fastest", "Fastest"], ["safer", "Safer roads"]].map(([k, label]) => (
                <button
                  type="button"
                  key={k}
                  id={`ro-${k}`}
                  role="radio"
                  aria-checked={value.prefer === k}
                  className={value.prefer === k ? "chosen" : undefined}
                  disabled={locked}
                  onClick={() => value.prefer !== k && onChange({ ...value, prefer: k })}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          {locked ? (
            <p className="ro-locked">
              <Lock size={13} aria-hidden="true" />
              You can change these after this ride.
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

// What the bike leg rides over (cobblestone next to a dock, why the safer route, ...). "bad": a warning,
// marked with a red alert icon; the text itself stays black like every other line.
const RED_NOTES = new Set(["cobblestone", "closure"]);

function RoadNotes({ leg }) {
  const notes = leg?.road_notes || [];
  if (!notes.length) return null;
  return (
    <ul className="road-notes">
      {notes.map((n, i) => {
        const bad = RED_NOTES.has(n.kind);
        const Icon = bad ? TriangleAlert : Info;
        return (
          <li key={i} className={bad ? "bad" : n.kind}>
            <Icon size={14} aria-hidden="true" />
            <span>{n.text}</span>
          </li>
        );
      })}
    </ul>
  );
}

function AddressField({ id, value, onValue, pickedRef, required, placeholder, className, spoken, ariaLabel }) {
  const [items, setItems] = useState([]);
  const [note, setNote] = useState(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [pending, setPending] = useState(false);   // a lookup is due or in flight: show skeleton rows
  const session = useRef(null);
  const seq = useRef(0);
  const timer = useRef(null);
  const inputRef = useRef(null);

  function close() {
    setOpen(false);
    setActive(-1);
    setPending(false);
  }

  async function fillZip(it, shown) {
    try {
      const p = await post("/api/place", { place_id: it.place_id });
      if (inputRef.current?.value !== shown) return;
      const first = p.address.split(",")[0].toLowerCase();
      const sameName = first === it.label.toLowerCase() || /^\d/.test(it.label);
      onValue(sameName ? p.address : `${it.label}, ${p.address}`);
      // gid: Google's place ID, kept so a saved trip stores the ID and not Google's coordinates.
      pickedRef.current = { lat: p.lat, lon: p.lon, label: it.label, gid: it.place_id };
    } catch { /* keep the place ID; /api/plan can still resolve it */ }
  }

  function pick(i, list) {
    const it = list[i];
    const shown = it.detail ? `${it.label}, ${it.detail}` : it.label;
    onValue(shown);
    pickedRef.current = it.place_id ? { place_id: it.place_id } : { lat: it.lat, lon: it.lon, label: it.label };
    session.current = null;
    close();
    inputRef.current?.dispatchEvent(new CustomEvent("place-picked"));
    if (it.place_id) fillZip(it, shown);
  }

  async function lookup(q, fromSpeech = false) {
    const mine = ++seq.current;
    session.current ||= newSession();
    try {
      const res = await fetch(`/api/suggest?q=${encodeURIComponent(q)}&session=${session.current}`);
      const data = await res.json();
      if (mine !== seq.current) return;
      setPending(false);
      if (!fromSpeech && document.activeElement !== inputRef.current) return;
      if (!res.ok) {
        setItems([]);
        setNote(data.error);
        setOpen(true);
        return;
      }
      setItems(data);
      setNote(data.length ? null : "No matches in New York City");
      setOpen(true);
      setActive(-1);
    } catch {
      if (mine === seq.current) {
        setPending(false);
        setItems([]);
        setNote("Suggestions unavailable right now");
        setOpen(true);
      }
    }
  }

  function onInput(e) {
    pickedRef.current = null;
    onValue(e.target.value);
    clearTimeout(timer.current);
    const q = e.target.value.trim();
    if (q.length < 3) {
      seq.current += 1;
      setItems([]);
      close();
      return;
    }
    setPending(true);
    timer.current = setTimeout(() => lookup(q), 250);
  }

  useEffect(() => {
    if (!spoken) return undefined;
    pickedRef.current = null;
    clearTimeout(timer.current);
    const q = value.trim();
    if (q.length < 3) {
      seq.current += 1;
      setItems([]);
      close();
      return undefined;
    }
    setPending(true);
    timer.current = setTimeout(() => lookup(q, true), 250);
    return () => clearTimeout(timer.current);
    // spoken bumps once per recognition result; value is the transcript from that render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spoken]);

  function onKeyDown(e) {
    if (e.key === "Escape") {
      close();
      return;
    }
    if (!open || !items.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((i) => (i + 1) % items.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => (i - 1 + items.length) % items.length);
    } else if (e.key === "Enter" && active >= 0) {
      e.preventDefault();
      pick(active, items);
    }
  }

  const skeleton = pending && !items.length && !note;
  const shown = (open && (items.length || note)) || skeleton;

  return (
    <span className="ac">
      <input
        id={id}
        ref={inputRef}
        type="text"
        placeholder={placeholder}
        maxLength={200}
        required={required}
        autoComplete="off"
        role="combobox"
        aria-label={ariaLabel}
        aria-autocomplete="list"
        aria-expanded={shown ? "true" : "false"}
        aria-controls={`${id}-list`}
        aria-activedescendant={active >= 0 ? `${id}-list-${active}` : undefined}
        className={className}
        value={value}
        onChange={onInput}
        onKeyDown={onKeyDown}
        onBlur={close}
      />
      <ul className="ac-list" id={`${id}-list`} role="listbox" hidden={!shown}>
        {items.map((it, i) => (
          <li
            key={`${it.place_id || it.label}-${i}`}
            id={`${id}-list-${i}`}
            role="option"
            aria-selected={i === active}
            onMouseDown={(e) => {
              e.preventDefault();
              pick(i, items);
            }}
          >
            <span className="ac-icon"><MapPin size={16} aria-hidden="true" /></span>
            <span className="main">{it.label}</span>
            <span className="sub">{it.detail || ""}</span>
          </li>
        ))}
        {note ? <li className="note">{note}</li> : null}
        {skeleton
          ? [72, 58, 66].map((w) => (
            <li key={w} className="ac-sk" aria-hidden="true">
              <span className="sk sk-icon" />
              <span className="sk sk-line" style={{ width: `${w}%` }} />
              <span className="sk sk-line sk-thin" style={{ width: `${w - 24}%` }} />
            </li>
          ))
          : null}
      </ul>
    </span>
  );
}

function prepLeg(leg, endLabel) {
  const pts = leg.path;
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + meters(pts[i - 1], pts[i]));
  const total = Math.max(cum[cum.length - 1], 1);
  const stepSum = leg.steps.reduce((sum, t) => sum + t.meters, 0) || total;
  let acc = 0;
  const turns = leg.steps.map((t) => {
    const at = (acc * total) / stepSum;
    acc += t.meters;
    return { ...t, at };
  });
  return { ...leg, pts, cum, total, turns, seconds: Math.max(leg.minutes * 60, 30), endLabel };
}

function pointAt(leg, d) {
  const { pts, cum } = leg;
  if (d <= 0) return { pos: pts[0], heading: bearing(pts[0], pts[1] || pts[0]) };
  for (let i = 1; i < pts.length; i++) {
    if (cum[i] >= d) {
      const f = (d - cum[i - 1]) / Math.max(cum[i] - cum[i - 1], 1e-9);
      const a = pts[i - 1];
      const b = pts[i];
      return { pos: [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f], heading: bearing(a, b) };
    }
  }
  const n = pts.length;
  return { pos: pts[n - 1], heading: bearing(pts[Math.max(n - 2, 0)], pts[n - 1]) };
}

function dotsFor(p, endDock, origin) {
  const dots = [];
  if (origin) dots.push([origin, "start", "Start"]);
  if (p.start_dock) dots.push([p.start_dock, "pick", `Pick up: ${p.start_dock.name}`]);
  dots.push([endDock, "drop", `Drop off: ${endDock.name}`]);
  dots.push([p.destination, "dest", "Destination"]);
  return dots;
}

function gmapsHref(a, b, mode = "bicycling") {
  return `https://www.google.com/maps/dir/?api=1&travelmode=${mode}&origin=${a.lat},${a.lon}&destination=${b.lat},${b.lon}`;
}

const STEP_ICON = { WALK: Footprints, BICYCLE: Bike, ARRIVE: Flag };

// One stop on the itinerary timeline. The title reads "<verb> <place>", e.g. "Walk 4 min to Home Corner".
function Step({ mode, verb, place, detail, turns, last, children }) {
  const Icon = STEP_ICON[last ? "ARRIVE" : mode] || Footprints;
  const cls = mode === "BICYCLE" ? "step-bike" : "step-walk";
  return (
    <li className={`step ${cls}${last ? " step-arrive" : ""}`}>
      <span className="step-node"><Icon size={18} aria-hidden="true" /></span>
      <div className="step-body">
        <div className="step-title">
          {verb} <strong>{place}</strong>
        </div>
        {detail ? <div className="detail">{detail}</div> : null}
        {children}
        {turns && turns.length ? (
          <details className="turns-toggle" open={mode === "BICYCLE"}>
            <summary>
              {turns.length} {turns.length === 1 ? "turn" : "turns"}
              <ChevronDown size={14} aria-hidden="true" />
            </summary>
            <ol className="turns">
              {turns.map((t, i) => (
                <li key={i}>
                  <ManeuverIcon kind={t.maneuver} size={16} />
                  <span>{t.text}</span>
                  <span className="dist">{distance(t.meters)}</span>
                </li>
              ))}
            </ol>
          </details>
        ) : null}
      </div>
    </li>
  );
}

// "Filling fast nearby": the dock and its nearest neighbours lost several free docks (or bikes) in the last
// 15 minutes (app/nearby.py). An early warning the Citi Bike app doesn't give. Facts only, no words for odds.
function AreaNote({ trend, id }) {
  if (!trend?.notable) return null;
  const n = -trend.change;
  return (
    <span className="area-note" id={id}>
      <TrendingDown size={14} aria-hidden="true" />
      {trend.count === "docks"
        ? `Filling fast nearby: ${n} fewer free docks in the last ${trend.minutes} min`
        : `Emptying fast nearby: ${n} fewer bikes in the last ${trend.minutes} min`}
    </span>
  );
}

// Broken equipment from the live feed. Citi Bike already leaves it out of the counts we show, so this only
// warns. Drop-off: any dock out of service (about 1 dock in 12 has one). Pick-up: only when broken bikes
// outnumber working ones; nearly every dock has a broken bike or two, and saying so everywhere is noise.
function ServiceNote({ dock, kind, id }) {
  if (!dock) return null;
  let text = null;
  if (kind === "drop" && dock.docks_disabled > 0) {
    text = `${dock.docks_disabled} ${dock.docks_disabled === 1 ? "dock" : "docks"} out of service here`;
  } else if (kind === "pick" && dock.bikes_disabled >= 3 && dock.bikes_disabled >= dock.bikes) {
    text = `More broken bikes than working ones here (${dock.bikes_disabled} broken)`;
  }
  if (!text) return null;
  return (
    <span className="area-note" id={id}>
      <Wrench size={14} aria-hidden="true" />
      {text}
    </span>
  );
}

// "Why this dock?": when the suggested drop-off isn't the one nearest the destination, say what it trades,
// in minutes and %, e.g. "1 min longer than University Pl, but 100% vs 70% chance of room."
function whyThisDock(docks, suggestedId) {
  const s = docks.find((d) => d.station_id === suggestedId);
  if (!s || docks.length < 2 || s.chance_open == null) return null;
  const nearest = docks.reduce((a, b) => (b.walk_minutes < a.walk_minutes ? b : a));
  if (nearest.station_id === s.station_id || nearest.chance_open == null) return null;
  const diff = (s.bike_minutes + s.walk_minutes) - (nearest.bike_minutes + nearest.walk_minutes);
  const time = diff >= 0.5 ? `${Math.round(diff)} min longer than ${nearest.name}`
    : diff <= -0.5 ? `${Math.round(-diff)} min faster than ${nearest.name}`
      : `About as fast as ${nearest.name}`;
  if (s.chance_open === nearest.chance_open) return `${time}, same chance of room.`;
  const odds = `${s.chance_open}% vs ${nearest.chance_open}% chance of room`;
  return diff >= 0.5 && s.chance_open > nearest.chance_open ? `${time}, but ${odds}.` : `${time}, and ${odds}.`;
}

// The two numbers a rider plans around, side by side at the top of the trip: the % chance of a bike at
// the pick-up dock and of room at the drop-off dock, when they get there. Plain % only.
// How the drop-off % held up on days the model never trained on (tandem-model, model/output/v5_summary.json
// "calibration", sim_trees: leave-weeks-out tests on Oct 14 - Dec 1, 2026). Said 80-90%: room 84% of the time;
// said 90-100%: room 99.2% of the time, and 92% of all calls fall in that band (why so many docks read 100%).
// Room at the drop-off only: there is no such table for bikes at the pick-up yet. Update after a retrain.
const TRACK_RECORD = "When we've said 90% or more for an open dock, there was room 99 times in 100 on days our model hadn't seen.";

function OddsRow({ pick, drop }) {
  const items = [
    pick?.chance_bike != null && { key: "pick", pct: pick.chance_bike, label: pick.chance_label, what: "Bike waiting", name: pick.name },
    drop?.chance_open != null && { key: "drop", pct: drop.chance_open, label: drop.chance_label, what: "Open dock", name: drop.name },
  ].filter(Boolean);
  if (!items.length) return null;
  return (
    <div id="odds" className="odds">
      {items.map((o) => (
        <div key={o.key} className="odds-item" id={`odds-${o.key}`}>
          <ChanceRing pct={o.pct} label={o.label} size={44} />
          <span className="odds-copy">
            <strong>{o.what}</strong>
            <span>{o.name}</span>
          </span>
        </div>
      ))}
      {drop?.chance_open != null && (
        <p id="odds-track" className="odds-track">
          <Info size={13} aria-hidden="true" />
          <span>{TRACK_RECORD}</span>
        </p>
      )}
    </div>
  );
}

// The pick-up dock's % chance that a bike is still there when the rider walks up, and its backup.
// Citi Bike's own link for this dock (from its feed), for the rider's phone. Tandem can't unlock bikes
// itself, so this opens the Citi Bike app on its QR scanner. Null when the feed gives no link.
function unlockHref(dock) {
  const u = dock?.unlock;
  if (!u) return null;
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent)
    || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  return (ios ? u.ios || u.android : u.android || u.ios) || null;
}

// "Unlock in Citi Bike": opens in a new tab so Tandem (and the trip) stays open behind it.
function UnlockLink({ dock, id, compact }) {
  const href = unlockHref(dock);
  if (!href) return null;
  return (
    <a id={id} className={`unlock${compact ? " unlock-compact" : ""}`} href={href} target="_blank" rel="noopener noreferrer">
      <LockOpen size={compact ? 15 : 19} aria-hidden="true" />
      Unlock in Citi Bike
      <ExternalLink size={compact ? 13 : 15} aria-hidden="true" className="unlock-out" />
    </a>
  );
}

function StartChance({ dock }) {
  if (dock.chance_bike == null) return null;
  return (
    <div id="start-chance">
      <ChanceRing pct={dock.chance_bike} label={dock.chance_label} size={42} />
      <span>
        chance a bike is still there when you arrive · expect {dock.bikes_range[0]}–{dock.bikes_range[1]} bikes
        {dock.backup ? <> · Backup: {dock.backup.name}</> : null}
        <AreaNote trend={dock.area_trend} id="start-area" />
        <ServiceNote dock={dock} kind="pick" id="start-service" />
      </span>
    </div>
  );
}

// "Just walk": shown when walking is within 2 minutes of the bike trip. Suggested when it is
// faster, and also when the weather makes biking a poor choice (then it can be a little slower).
function JustWalk({ walk, bikeMinutes, chosen, loading, onPick }) {
  const diff = Math.round(walk.minutes - bikeMinutes);
  const vs = walk.suggested && diff > 0
    ? `${diff} min slower than biking, better in this weather`
    : walk.suggested
      ? `${Math.max(1, -diff)} min faster than biking`
      : diff <= 0 ? "about the same as biking" : `${diff} min slower than biking, no dock to worry about`;
  return (
    <div id="just-walk" className={`card${walk.suggested ? " suggested" : ""}`}>
      <span className="jw-icon"><Footprints size={20} aria-hidden="true" /></span>
      <div>
        <div className="jw-title">
          Just walk · {mins(walk.minutes)}
          {walk.suggested ? <span className="badge">Suggested</span> : null}
        </div>
        <div className="jw-sub">{vs}</div>
      </div>
      <button type="button" id="walk-toggle" className="btn btn-secondary btn-sm" onClick={onPick} disabled={loading}>
        {loading ? <LoaderCircle size={15} className="spin" aria-hidden="true" /> : null}
        {loading ? "Loading…" : chosen ? "Show bike route" : "Walking route"}
      </button>
    </div>
  );
}

// One line on the plan, above the arrival time. Missing when the forecast didn't arrive.
function WeatherNote({ weather }) {
  if (!weather?.note) return null;
  const caution = weather.advice === "walk" || weather.advice === "exposed";
  const Icon = caution ? Umbrella : CloudSun;
  return (
    <p id="weather" className={caution ? "caution" : undefined}>
      <Icon size={16} aria-hidden="true" />
      <span>{weather.note}</span>
    </p>
  );
}

// The drop-off docks the planner rated, best expected time first; the suggested one is pre-selected.
function DockPicker({ docks, suggestedId, chosenId, walkToStart, loadingId, onPick, arrive = clock }) {
  const why = whyThisDock(docks, suggestedId);
  // Nearby docks share neighbours, so the area note is shown once, for the dock the rider has chosen.
  const chosenTrend = docks.find((d) => d.station_id === chosenId)?.area_trend;
  return (
    <div id="dock-picker" role="radiogroup" aria-label="Choose your drop-off dock">
      {docks.map((d) => {
        const chosen = d.station_id === chosenId;
        return (
          <button
            type="button"
            key={d.station_id}
            role="radio"
            aria-checked={chosen}
            className={`dock${chosen ? " chosen" : ""}`}
            onClick={() => onPick(d)}
          >
            <span className="dock-radio"><Check size={12} strokeWidth={3.2} aria-hidden="true" /></span>
            <span className="dock-main">
              <span className="dock-name">
                {d.name}
                {d.station_id === suggestedId ? <span className="badge">Suggested</span> : null}
              </span>
              <span className="dock-sub">
                {loadingId === d.station_id
                  ? <><span className="sk sk-line" style={{ width: "72%" }} /><span className="sr-only">Loading route…</span></>
                  : `Arrive ${arrive(walkToStart + d.bike_minutes + d.walk_minutes)} · ${mins(d.walk_minutes)} walk · ${d.docks_range[0]}–${d.docks_range[1]} open`}
              </span>
            </span>
            <ChanceRing pct={d.chance_open} label={d.chance_label} />
          </button>
        );
      })}
      <AreaNote trend={chosenTrend} id="end-area" />
      <ServiceNote dock={docks.find((d) => d.station_id === chosenId)} kind="drop" id="end-service" />
      {why ? (
        <p id="why-dock">
          <Info size={15} aria-hidden="true" />
          <span><strong>Why this dock?</strong> {why}</span>
        </p>
      ) : null}
      <p className="dock-note">% chance of room when you get there. Arrival times assume the dock has room.</p>
    </div>
  );
}

// A ride in progress is saved here so a reload resumes it (J3). Cleared when the ride ends.
const RIDE_KEY = "tandem.ride";
const RIDE_MAX_AGE_MS = 3 * 60 * 60 * 1000;   // older than 3 hours: the ride is over, start fresh
const SAVE_EVERY_MS = 2000;
const START_CHECK_MS = 30000;   // pick-up dock re-check while walking (PRD says ~1 min; 30 s for fast sims)
// What a ride knows about the phone's position. The last fix from before Start is used straight away.
const GPS_FIELDS = () => ({
  gps: null, accuracy: 0, heading: null, lastFix: 0, fresh: false, gpsError: null,
  lastOffRoute: -Infinity, refetching: false, reachedDock: null,
});
const AT_DOCK_M = 40;           // this close to a dock: show "Got a bike" / "End ride"
const LEFT_DOCK_M = 120;        // walked/rode this far from a dock without tapping: assume they're through it
const ARRIVED_M = 30;           // this close to the end of a leg with no dock (destination, own-bike parking): done
const OFF_ROUTE_M = 60;         // a walking leg this far off the route: fetch a new one from here
const REROUTE_EVERY_MS = 20000; // at most one off-route fetch per 20 s
const GPS_STALE_MS = 20000;     // no fix for this long: say so in the banner

// Where a GPS fix falls on a leg: `d` = metres along the path to the closest point, `off` = metres
// from the path. Flat projection around the fix; fine at city scale.
function snapToLeg(leg, pos) {
  const { pts, cum } = leg;
  if (pts.length < 2) return { d: 0, off: meters(pts[0], pos) };
  const kx = 111320 * Math.cos(rad(pos[0]));
  const ky = 110540;
  const xy = (q) => [(q[1] - pos[1]) * kx, (q[0] - pos[0]) * ky];
  let best = { d: 0, off: Infinity };
  for (let i = 1; i < pts.length; i++) {
    const [ax, ay] = xy(pts[i - 1]);
    const [bx, by] = xy(pts[i]);
    const dx = bx - ax;
    const dy = by - ay;
    const len2 = dx * dx + dy * dy;
    const f = len2 ? Math.min(1, Math.max(0, -(ax * dx + ay * dy) / len2)) : 0;
    const off = Math.hypot(ax + dx * f, ay + dy * f);
    if (off < best.off) best = { d: cum[i - 1] + f * (cum[i] - cum[i - 1]), off };
  }
  return best;
}
const SHARE_GPS_MS = 10000;      // ...and a real ride this often

function saveRide(t, n) {
  try {
    localStorage.setItem(RIDE_KEY, JSON.stringify({
      v: 1,
      savedAt: Date.now(),
      trip: { base: t.base, plan: t.plan, end: t.end, destination: t.destination, fields: t.fields, ends: t.ends },
      nav: { legs: n.legs, i: n.i, d: n.d, origin: n.origin, reported: n.reported, answered: n.answered, version: n.version },
    }));
  } catch { /* storage full or blocked (private mode): the ride just isn't resumable */ }
}

function loadRide() {
  try {
    const s = JSON.parse(localStorage.getItem(RIDE_KEY) || "null");
    if (s && s.v === 1 && Date.now() - s.savedAt < RIDE_MAX_AGE_MS && s.nav?.legs?.length) return s;
  } catch { /* unreadable: ignore */ }
  clearRide();
  return null;
}

function clearRide() {
  try { localStorage.removeItem(RIDE_KEY); } catch { /* blocked */ }
}

const dollars = (x) => `$${x.toFixed(2)}`;

// Citi Bike charges per minute past the included ride time (30 min single ride / day pass,
// 45 min members). Numbers only (C18).
function RideFee({ fee }) {
  if (!fee) return null;
  const member = fee.member_over_minutes
    ? `Members: ${fee.member_over_minutes} min over ${fee.member_included} = ${dollars(fee.member_extra)} extra.`
    : `Members: ${fee.member_included} min included, $0 extra.`;
  return (
    <p id="ride-fee">
      <CircleDollarSign size={16} aria-hidden="true" />
      <span>
        Bike leg {fee.bike_minutes} min: {fee.pass_over_minutes} min over {fee.pass_included} ={" "}
        {dollars(fee.pass_extra)} extra on a single ride or day pass. {member}
      </span>
    </p>
  );
}

// Banner icon for the next maneuver, or the end of the leg when no turn is left.
const bannerIcon = (next, lastLeg) => (next ? next.maneuver || "STRAIGHT" : lastLeg ? "arrive" : "dock");

export default function App() {
  const [liveStatus, setLiveStatus] = useState({ state: "loading", word: "Connecting", age: "", text: "Connecting to Citi Bike…" });
  const [origin, setOrigin] = useState("");
  const [destination, setDestination] = useState("");
  const [located, setLocated] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [plan, setPlan] = useState(null);
  const [navigating, setNavigating] = useState(false);
  const [nearDock, setNearDock] = useState(null);     // "pick" | "drop": rider is at a dock, show the buttons
  const [arrived, setArrived] = useState(false);
  const [banner, setBanner] = useState(null);
  const [rerouteCard, setRerouteCard] = useState(null);   // a reroute the rider must not miss, until "Got it"
  const [log, setLog] = useState([]);
  const [link, setLink] = useState("#");
  const [audioOn, setAudioOn] = useState(loadAudio);
  const [lastLine, setLastLine] = useState("");
  const [dockArrived, setDockArrived] = useState(false);
  const [checkedIn, setCheckedIn] = useState(false);   // a real ride's drop-off question answered (or skipped)
  useEffect(() => { if (!dockArrived) setCheckedIn(false); }, [dockArrived]);
  const [speechOk, setSpeechOk] = useState(speechRecognitionSupported);
  const [listening, setListening] = useState(null);
  const [spoken, setSpoken] = useState({ origin: 0, destination: 0 });
  const [loadingDock, setLoadingDock] = useState(null);
  const [walking, setWalking] = useState(false);       // showing the "just walk" route
  const [loadingWalk, setLoadingWalk] = useState(false);
  const [mapStatus, setMapStatus] = useState("loading");
  const [routeOptions, setRouteOptions] = useState(loadOptions);
  const [rideMode, setRideMode] = useState(loadMode);   // "citibike" | "own" (My bike)
  const [loadingPark, setLoadingPark] = useState(null); // My bike: the parking spot being switched to
  const [home, setHome] = useState(loadHome);
  const [homeNotice, setHomeNotice] = useState("");
  const [savedPlaces, setSavedPlaces] = useState(loadPlaces);
  const [placesOpen, setPlacesOpen] = useState(false);
  const [placeLabel, setPlaceLabel] = useState("");
  const [placeAddress, setPlaceAddress] = useState("");
  const [sharing, setSharing] = useState(loadShare);   // Share my ETA: {id, key, path} while a link is live
  const [shareMsg, setShareMsg] = useState("");
  const [shareBusy, setShareBusy] = useState(false);
  const [trips, setTrips] = useState(loadTrips);
  const [tripNote, setTripNote] = useState(null);     // {text, undo?}: a trip was saved or removed
  const [tripBusy, setTripBusy] = useState(null);     // the saved trip being planned
  const [leaveIn, setLeaveIn] = useState(0);          // plan ahead: minutes from now (0 = now)
  const [, setTick] = useState(0);                    // keeps "Plan for 5:40 PM" on the right minute

  const here = useRef(null);
  const originPicked = useRef(null);
  const destPicked = useRef(null);
  const placePicked = useRef(null);
  const trip = useRef(null);
  const nav = useRef(null);
  const mapEl = useRef(null);
  const navEl = useRef(null);
  const recRef = useRef(null);
  const listeningRef = useRef(null);
  const resumeRef = useRef(null);
  const resultEl = useRef(null);
  const revealPlan = useRef(false);   // a fresh plan on a phone: scroll the answer into view once
  const guideRef = useRef(null);
  const audioRef = useRef(audioOn);
  const wakeRef = useRef(null);
  const wakeGen = useRef(0);
  const gpsRef = useRef(() => {});
  const gpsErrorRef = useRef(() => {});
  const optionsRef = useRef(routeOptions);
  const modeRef = useRef(rideMode);
  const shareRef = useRef(sharing);
  const shareSent = useRef({ at: 0, route: "" });   // when a position last went out, and for which route
  const lastFixAt = useRef(0);                      // when lastFix came in (performance.now())
  const lastFix = useRef(null);                     // the last GPS position on a real ride
  const leaveRef = useRef(leaveIn);
  audioRef.current = audioOn;
  shareRef.current = sharing;
  optionsRef.current = routeOptions;
  modeRef.current = rideMode;
  leaveRef.current = leaveIn;

  function say(line) {
    if (!line) return;
    setLastLine(line);
    if (!audioRef.current) return;
    speak(line);
  }

  function armSpeech() {
    speak("");
  }

  async function acquireWakeLock() {
    const gen = wakeGen.current + 1;
    wakeGen.current = gen;
    try {
      if (!navigator.wakeLock) return;
      const lock = await navigator.wakeLock.request("screen");
      if (wakeGen.current !== gen) {
        try { await lock.release(); } catch { /* already released */ }
        return;
      }
      wakeRef.current = lock;
    } catch { /* unsupported or the page is in the background */ }
  }

  async function releaseWakeLock() {
    wakeGen.current += 1;
    const lock = wakeRef.current;
    wakeRef.current = null;
    try { await lock?.release(); } catch { /* already released */ }
  }

  function writeSpoken(field, text) {
    const clipped = text.slice(0, 200);
    if (field === "origin") {
      setOrigin(clipped);
      here.current = null;
      setLocated(false);
      originPicked.current = null;
    } else {
      setDestination(clipped);
      destPicked.current = null;
    }
    setSpoken((prev) => ({ ...prev, [field]: prev[field] + 1 }));
  }

  function stopListening() {
    listeningRef.current = null;
    setListening(null);
    const rec = recRef.current;
    recRef.current = null;
    try { rec?.abort(); } catch { /* already stopped */ }
  }

  function startListening(field) {
    const Ctor = recognitionConstructor();
    if (!Ctor) {
      setSpeechOk(false);
      return;
    }
    const previous = recRef.current;
    const rec = new Ctor();
    rec.continuous = true;
    rec.interimResults = true;
    rec.lang = "en-US";
    rec.onresult = (event) => {
      if (listeningRef.current !== field || recRef.current !== rec) return;
      let raw = "";
      for (let i = 0; i < event.results.length; i++) raw += event.results[i][0].transcript;
      const { text, stop } = applyTranscript(raw);
      writeSpoken(field, text);
      if (stop) stopListening();
    };
    rec.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        setSpeechOk(false);
        stopListening();
      }
    };
    rec.onend = () => {
      if (listeningRef.current === field && recRef.current === rec) {
        try { rec.start(); } catch { /* browser still holds the mic */ }
      }
    };
    recRef.current = rec;
    listeningRef.current = field;
    setListening(field);
    writeSpoken(field, "");
    try { previous?.abort(); } catch { /* already stopped */ }
    try {
      rec.start();
    } catch {
      stopListening();
    }
  }

  useEffect(() => {
    if (!tripNote) return undefined;
    const id = setTimeout(() => setTripNote(null), 8000);
    return () => clearTimeout(id);
  }, [tripNote]);

  useEffect(() => {
    if (!leaveIn) return undefined;
    const id = setInterval(() => setTick((n) => n + 1), 20000);
    return () => clearInterval(id);
  }, [leaveIn]);

  // Pink mode (Cmd/Ctrl+Shift+P): recolor the map, and say which look is on for a moment.
  const [themeNote, setThemeNote] = useState(null);
  useEffect(() => {
    let timer;
    const stop = listenForThemeShortcut((pink) => {
      refreshMapTheme();
      setThemeNote({ text: pink ? "Pink mode" : "Classic mode", key: Date.now() });
      clearTimeout(timer);
      timer = setTimeout(() => setThemeNote(null), 1800);
    });
    return () => { stop(); clearTimeout(timer); };
  }, []);

  useEffect(() => {
    let stop = false;
    async function refreshLive() {
      try {
        const d = await (await fetch("/api/live")).json();
        if (!stop) {
          setLiveStatus(d.with_status
            ? { state: "live", word: "Live", age: humanAge(d.age_seconds), text: `Live Citi Bike data · updated ${humanAge(d.age_seconds)}` }
            : { state: "loading", word: "Loading", age: "", text: "Loading live Citi Bike data…" });
        }
      } catch {
        if (!stop) setLiveStatus({ state: "down", word: "Offline", age: "", text: "Live Citi Bike data unavailable right now." });
      }
    }
    refreshLive();
    const id = setInterval(refreshLive, 10000);
    return () => {
      stop = true;
      clearInterval(id);
    };
  }, []);

  function logLine(text, cls) {
    setLog((lines) => [{ text, cls }, ...lines]);
  }

  function logRedNotes(leg) {
    for (const note of leg?.road_notes || []) if (RED_NOTES.has(note.kind)) logLine(note.text, "reroute");
  }

  function showPlan(p, end = p.end_dock) {
    if (isOwn(p)) {
      setLink(gmapsHref(p.origin, p.destination));
      drawRoute(mapEl.current, ownDots(p), p.route);
      return;
    }
    setLink(gmapsHref(p.start_dock, end));
    drawRoute(mapEl.current, dotsFor(p, end, p.origin), p.route);
  }

  // Swap between the bike plan and the "just walk" route (fetched once, on the first tap).
  async function toggleWalk() {
    const t = trip.current;
    if (!t || navigating) return;
    if (walking) {
      setWalking(false);
      showPlan(t.plan, t.end);
      return;
    }
    if (!t.walk) {
      setLoadingWalk(true);
      try {
        const r = await post("/api/walk-route", {
          origin: { lat: t.base.origin.lat, lon: t.base.origin.lon },
          destination: t.destination,
        });
        t.walk = { ...r.route[0], minutes: t.base.just_walk.minutes };
      } catch (err) {
        setError(`Couldn't load the walking route: ${err.message}`);
        return;
      } finally {
        setLoadingWalk(false);
      }
    }
    if (trip.current !== t) return;
    setWalking(true);
    setLink(gmapsHref(t.base.origin, t.base.destination, "walking"));
    drawRoute(mapEl.current, [[t.base.origin, "start", "Start"], [t.base.destination, "dest", "Destination"]], [t.walk]);
  }

  useEffect(() => {
    if (plan && !nav.current) showPlan(plan, trip.current?.end || plan.end_dock);
    if (plan && resumeRef.current) {
      const saved = resumeRef.current;
      resumeRef.current = null;
      mapReady().then(() => { if (trip.current) startNav(saved); });
    }
    if (plan) mapReady().then(() => setMapStatus(mapAvailable() ? "ready" : "off"));
    if (plan && revealPlan.current) {
      revealPlan.current = false;
      if (window.matchMedia?.("(max-width: 959px)").matches) {
        resultEl.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }
    // Draw once when a plan arrives. Later redraws go through the nav helpers.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plan]);

  useEffect(() => {
    if (!plan || (!navigating && (!audioOn || dockArrived))) {
      releaseWakeLock();
      return undefined;
    }
    acquireWakeLock();
    return () => { releaseWakeLock(); };
    // The lock follows the route, not the identity of the helper functions.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audioOn, plan, dockArrived, navigating]);

  useEffect(() => {
    if (!plan || !navigator.geolocation?.watchPosition) return undefined;
    const watch = navigator.geolocation.watchPosition(
      (pos) => gpsRef.current(pos),
      (err) => gpsErrorRef.current(err),
      { enableHighAccuracy: true, maximumAge: 1000, timeout: 15000 },
    );
    return () => navigator.geolocation.clearWatch(watch);
  }, [plan]);

  // A reload mid-ride: bring the trip back where it was (J3).
  useEffect(() => {
    const saved = loadRide();
    if (!saved) return;
    trip.current = { ...saved.trip, routes: {} };
    resumeRef.current = saved;
    setOrigin(saved.trip.fields?.origin || saved.trip.base?.origin?.label || "");
    setDestination(saved.trip.fields?.destination || saved.trip.plan.destination?.label || "");
    setPlan(saved.trip.plan);
  }, []);

  function locate() {
    setError("");
    setOrigin("Finding you…");
    setLocated(false);
    navigator.geolocation.getCurrentPosition(
      (p) => {
        here.current = { lat: p.coords.latitude, lon: p.coords.longitude };
        originPicked.current = null;
        setOrigin("Current location");
        setLocated(true);
      },
      (err) => {
        setOrigin("");
        setError(`Couldn't get your location: ${err.message || "permission denied"}. Type your address instead.`);
      },
    );
  }

  // Tap the mic again to stop listening.
  function toggleListening(field) {
    if (listening === field) stopListening();
    else startListening(field);
  }

  // Return trip: swap the two boxes, keeping whatever each one had resolved to.
  function swapEnds() {
    const from = here.current
      ? { ...here.current, label: "Current location" }
      : originPicked.current;
    const to = destPicked.current;
    const fromText = origin;
    here.current = null;
    setLocated(false);
    setOrigin(destination);
    setDestination(fromText === "Finding you…" ? "" : fromText);
    originPicked.current = to && (to.place_id || to.lat != null) ? to : null;
    destPicked.current = from && (from.place_id || from.lat != null) ? from : null;
  }

  function rememberHome() {
    const label = destination.trim();
    if (!label) return;
    const next = {
      v: 1,
      label,
      place: destPicked.current && (destPicked.current.place_id || destPicked.current.lat != null)
        ? { ...destPicked.current }
        : { address: label },
    };
    const persisted = saveHome(next);
    setHome(next);
    setHomeNotice(persisted ? "Home saved on this device." : "Home saved for this visit.");
  }

  function goHome() {
    if (!home) return;
    setDestination(home.label);
    destPicked.current = home.place ? { ...home.place } : { address: home.label };
    setError("");
    setHomeNotice("Home filled in.");
  }

  function rememberPlace() {
    const label = placeLabel.trim();
    const address = placeAddress.trim();
    if (!label || !address) return;
    const match = savedPlaces.find((place) => place.label.toLowerCase() === label.toLowerCase());
    const place = {
      id: match?.id || (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`),
      label,
      address,
      place: placePicked.current && (placePicked.current.place_id || placePicked.current.lat != null)
        ? { ...placePicked.current }
        : { address },
    };
    const next = match
      ? savedPlaces.map((saved) => saved.id === match.id ? place : saved)
      : [...savedPlaces, place];
    const persisted = savePlaces(next);
    setSavedPlaces(next);
    setPlaceLabel("");
    setPlaceAddress("");
    placePicked.current = null;
    setHomeNotice(`${label} ${match ? "updated" : "saved"}${persisted ? " on this device" : " for this visit"}.`);
  }

  function togglePlaces() {
    setPlacesOpen((open) => {
      if (!open && !placeAddress.trim()) {
        setPlaceAddress(destination.trim());
        placePicked.current = destPicked.current ? { ...destPicked.current } : null;
      }
      return !open;
    });
  }

  function useSavedPlace(place) {
    setDestination(place.address);
    destPicked.current = place.place ? { ...place.place } : { address: place.address };
    setError("");
    setPlacesOpen(false);
    setHomeNotice(`${place.label} filled in.`);
  }

  function removeSavedPlace(id) {
    const removed = savedPlaces.find((place) => place.id === id);
    const next = savedPlaces.filter((place) => place.id !== id);
    savePlaces(next);
    setSavedPlaces(next);
    if (removed) setHomeNotice(`${removed.label} removed.`);
  }

  function stopNav() {
    if (shareRef.current) stopShare();   // a new plan, or the ride stopped: the link would be wrong
    if (nav.current) clearInterval(nav.current.timer);
    nav.current = null;
    clearRide();
    removeTracker();
    setNavigating(false);
    setNearDock(null);
    setArrived(false);
    setDockArrived(false);
    setBanner(null);
    setRerouteCard(null);
    setLastLine("");
    // A mid-ride reroute changed only the dock the rider was heading to (its time was from where they
    // were then). Back on the plan, show the trip as planned again, so the dock, its bike time and the
    // turns all match.
    if (isOwn(trip.current?.plan)) {
      // My bike: back to the route as planned (a mid-ride reroute started from where the rider was).
      const p = trip.current.plan;
      guideRef.current = createGuide(p.route[0], ownEnd(p));
      showPlan(p);
      return;
    }
    if (trip.current?.plan) trip.current.end = trip.current.plan.end_dock;
    if (trip.current?.plan?.route?.[1]) {
      guideRef.current = createGuide(trip.current.plan.route[1], trip.current.end);
    }
    if (trip.current) {
      drawRoute(
        mapEl.current,
        dotsFor(trip.current.plan, trip.current.end, trip.current.plan.origin),
        trip.current.plan.route,
      );
    }
  }

  async function onSubmit(event) {
    event?.preventDefault();   // no event when a changed route option re-plans the trip
    if (event) document.activeElement?.blur?.();   // closes any open suggestion list (and a phone keyboard)
    armSpeech();
    stopNav();
    setError("");
    const start = here.current || originPicked.current || (origin.trim() && { address: origin.trim() });
    if (!start) {
      setError("Enter where you're starting from, or use your location.");
      return;
    }
    if (!destPicked.current && !destination.trim()) {
      setError("Enter where you're going.");
      return;
    }
    const dest = destPicked.current || { address: destination.trim() };
    const ends = {
      from: storableEnd(here.current ? { current: true } : start, origin),
      to: storableEnd(dest, destination),
    };
    await runPlan(start, dest, { origin, destination }, ends);
  }

  // Ask for a plan and show it. fields: the address boxes as shown; ends: the trip as a saved trip keeps it.
  async function runPlan(start, dest, fields, ends) {
    setBusy(true);
    setWalking(false);
    try {
      const lead = leaveRef.current;
      const own = modeRef.current === "own";
      const p = await post(own ? "/api/own-bike" : "/api/plan", {
        route_options: optionsRef.current,
        origin: start,
        destination: dest,
        ...(lead ? { leave_in: lead } : {}),
      });
      p.planned_at = Date.now();
      if (isOwn(p)) {
        trip.current = {
          base: p,
          plan: p,
          end: null,
          destination: { lat: p.destination.lat, lon: p.destination.lon },
          routes: {},
          fields,
          ends,
          plannedAt: p.planned_at,
        };
        guideRef.current = createGuide(p.route[0], ownEnd(p));
        setDockArrived(false);
        revealPlan.current = true;
        setPlan(p);
        return;
      }
      trip.current = {
        base: p,
        plan: p,
        end: p.end_dock,
        destination: { lat: p.destination.lat, lon: p.destination.lon },
        routes: { [p.end_dock.station_id]: p.route.slice(1) },
        fields,   // the address boxes as typed, refilled after a reload
        ends,
        plannedAt: p.planned_at,   // for a real ride's check-in: how many minutes ahead the % was
      };
      guideRef.current = createGuide(p.route?.[1], p.end_dock);
      setDockArrived(false);
      revealPlan.current = true;
      setPlan(p);
    } catch (err) {
      setPlan(null);
      trip.current = null;
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  // A saved trip: fill both boxes and plan it now, with live data (and the Leave choice).
  function planSavedTrip(t) {
    if (busy || navigating) return;
    armSpeech();
    stopNav();
    if (listening) stopListening();
    setError("");
    setTripNote(null);
    setHomeNotice("");
    const next = touched(trips, t.id);
    setTrips(next);
    storeTrips(next);
    setDestination(t.to.label);
    destPicked.current = endPick(t.to);
    const dest = endBody(t.to);
    const ends = { from: t.from, to: t.to };
    const fields = (o) => ({ origin: o, destination: t.to.label });
    const go = (start, o) => {
      setTripBusy(t.id);
      runPlan(start, dest, fields(o), ends).finally(() => setTripBusy(null));
    };
    if (!t.from.current) {
      here.current = null;
      setLocated(false);
      setOrigin(t.from.label);
      originPicked.current = endPick(t.from);
      go(endBody(t.from), t.from.label);
      return;
    }
    // Saved from "Current location": ask where the rider is now.
    originPicked.current = null;
    here.current = null;
    setLocated(false);
    setOrigin("Finding you…");
    if (!navigator.geolocation) {
      setOrigin("");
      setError("Couldn't get your location on this browser. Type your address instead.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        here.current = { lat: pos.coords.latitude, lon: pos.coords.longitude };
        setOrigin("Current location");
        setLocated(true);
        go(here.current, "Current location");
      },
      (err) => {
        setOrigin("");
        setError(`Couldn't get your location: ${err.message || "permission denied"}. Type your address instead.`);
      },
    );
  }

  function saveTrip(name, ends) {
    const next = withTrip(trips, name, ends);
    const kept = storeTrips(next);
    setTrips(next);
    // The summary now says "Saved as …"; only say more when this browser wouldn't keep it.
    setTripNote(kept ? null : { text: `${next[0].name} is saved for this visit only.` });
  }

  function removeTrip(t) {
    const before = trips;
    const next = trips.filter((x) => x.id !== t.id);
    storeTrips(next);
    setTrips(next);
    setTripNote({
      text: `Removed ${t.name}.`,
      undo: () => {
        storeTrips(before);
        setTrips(before);
        setTripNote(null);
      },
    });
  }

  // Leave now or later: re-plan the trip on screen for the new start (not during a ride).
  function changeLeave(m) {
    setLeaveIn(m);
    leaveRef.current = m;
    if (trip.current && !navigating && !busy) onSubmit();
  }

  // Citi Bike or My bike: save it, and re-plan the trip on screen that way (not during a ride).
  function changeMode(m) {
    setRideMode(m);
    modeRef.current = m;
    saveMode(m);
    if (trip.current && !navigating) onSubmit();
  }

  // My bike: the rider picked another bike parking spot. Plan the same trip again, ending there.
  async function pickParking(spot) {
    const t = trip.current;
    if (!t || !isOwn(t.plan) || navigating || loadingPark != null) return;
    setLoadingPark(spot.id);
    setError("");
    try {
      const lead = t.plan.leave_in_minutes;
      const p = await post("/api/own-bike", {
        route_options: optionsRef.current,
        origin: t.plan.origin,
        destination: t.plan.destination,
        park_id: spot.id,
        ...(lead ? { leave_in: lead } : {}),
      });
      if (trip.current !== t) return;
      stopNav();   // a live share was for the old route
      p.planned_at = t.plan.planned_at;
      trip.current = { ...t, base: p, plan: p };
      guideRef.current = createGuide(p.route[0], ownEnd(p));
      showPlan(p);
      setPlan(p);
    } catch (err) {
      setError(`Couldn't switch the parking: ${err.message}`);
    } finally {
      setLoadingPark(null);
    }
  }

  // A route option changed: save it, and re-plan the trip on screen with it (not during a ride).
  function changeOptions(o) {
    setRouteOptions(o);
    optionsRef.current = o;
    saveOptions(o);
    if (trip.current && !navigating) onSubmit();
  }

  // The rider picked another drop-off dock: fetch its bike and walk legs (once), then show that plan.
  async function pickEnd(dock) {
    const t = trip.current;
    if (!t || navigating || dock.station_id === t.end.station_id || loadingDock) return;
    const base = t.base;
    let legs = t.routes[dock.station_id];
    if (!legs) {
      setLoadingDock(dock.station_id);
      try {
        const r = await post("/api/end-route", {
          route_options: optionsRef.current,
          start: { lat: base.start_dock.lat, lon: base.start_dock.lon },
          station_id: dock.station_id,
          destination: t.destination,
        });
        legs = r.route.map((leg, k) => ({ ...leg, minutes: k ? dock.walk_minutes : (leg.minutes ?? dock.bike_minutes) }));
        t.routes[dock.station_id] = legs;
      } catch (err) {
        setError(`Couldn't load the route to ${dock.name}: ${err.message}`);
        return;
      } finally {
        setLoadingDock(null);
      }
    }
    if (trip.current !== t) return;
    const shown = { ...dock, bike_minutes: legs[0].minutes };
    const view = {
      ...base,
      end_dock: shown,
      route: [base.route[0], ...legs],
      total_minutes: base.start_dock.walk_minutes + shown.bike_minutes + dock.walk_minutes,
    };
    t.plan = view;
    t.end = shown;
    setError("");
    setPlan(view);
  }

  function redrawNav() {
    const n = nav.current;
    const t = trip.current;
    const legs = n.legs.map((l, k) => ({ ...l, done: k < n.i || l.done }));
    if (n.own) {
      drawRoute(mapEl.current, ownDots(t.plan, n.origin), legs, { fit: false });
      return;
    }
    drawRoute(
      mapEl.current,
      dotsFor(
        { ...t.plan, start_dock: n.i === 0 ? t.plan.start_dock : null },
        t.end,
        n.origin,
      ),
      legs,
      { fit: false },
    );
  }

  function finishNav(leg) {
    clearInterval(nav.current.timer);
    nav.current.timer = null;
    clearRide();
    const at = nav.current.pos || leg.pts[leg.pts.length - 1];
    moveTracker(at, 0, true);
    if (shareRef.current) {
      // The friend sees "Arrived" for a while; the link then ends on its own.
      pushShare(at, { seconds_left: 0, leg: nav.current.legs.length - 1, arrived: true }, 0);
      shareRef.current = null;
      setSharing(null);
      setShareMsg("You've arrived. Your link shows that for 30 minutes, then stops working.");
    }
    setArrived(true);
    setRerouteCard(null);
    setBanner({
      reroute: false,
      arrow: "arrive",
      dist: "Arrived",
      text: leg.endLabel,
      then: "",
      eta: "",
      left: "",
      leg: "",
      progress: 1,
    });
  }

  // A reroute is the moment Tandem earns its keep, so it gets a card the rider can't miss (not just a
  // log line), and a buzz on phones that can vibrate. It stays until the rider taps "Got it".
  function showRerouteCard(kind, dock, reason) {
    setRerouteCard({
      kind,
      name: dock.name,
      pct: kind === "pick" ? dock.chance_bike : dock.chance_open,
      label: dock.chance_label,
      reason,
    });
    try { navigator.vibrate?.([180, 90, 180]); } catch { /* not allowed here: the card is enough */ }
  }

  function applyReroute(r) {
    const n = nav.current;
    const prev = trip.current?.end?.station_id;
    n.atDock = false;
    n.notice = null;
    setNearDock(null);
    const dock = r.new_end_dock;
    trip.current.end = dock;
    const doneLegs = n.legs.slice(0, n.i).map((l) => ({ ...l, done: true }));
    n.legs = [
      ...doneLegs,
      prepLeg(r.route[0], `Dock your bike at ${dock.name}`),
      prepLeg(r.route[1], `You've arrived at ${trip.current.plan.destination.label || "your destination"}`),
    ];
    n.d = 0;
    n.rerouteUntil = performance.now() + 3500;
    setBanner((b) => ({
      ...(b || {}),
      reroute: true,
      arrow: "reroute",
      dist: "Rerouting",
      text: `${r.reason} New dock: ${dock.name} (${dock.docks} open).`,
      then: "",
    }));
    logLine(`Rerouted: ${r.reason} Now heading to ${dock.name}.`, "reroute");
    showRerouteCard("drop", dock, r.reason);
    logRedNotes(r.route[0]);
    redrawNav();
    setLink(gmapsHref({ lat: n.pos[0], lon: n.pos[1] }, dock));
    if (dock && dock.station_id !== prev) {
      guideRef.current = createGuide(r.route?.[0], dock);
      setDockArrived(false);
      say(routeRerouteLine(guideRef.current));
    }
    saveRide(trip.current, n);
  }

  // At the pick-up dock the rider tapped "No bike": never use that dock again this ride, and plan again
  // from here (new pick-up dock with bikes + the walk to it, and the best drop-off from there).
  async function noBike() {
    const n = nav.current;
    const t = trip.current;
    if (!n || !t || n.busy) return;
    const dock = t.plan.start_dock;
    checkIn(dockAnswer(t, "pick", "no", false));
    if (!n.reported.includes(dock.station_id)) n.reported.push(dock.station_id);
    n.busy = true;
    setNearDock(null);
    saveRide(t, n);
    try {
      const r = await post("/api/reroute-start", {
        route_options: optionsRef.current,
        position: { lat: n.pos[0], lon: n.pos[1] },
        station_id: dock.station_id,
        destination: t.destination,
        exclude: n.reported,
      });
      if (nav.current !== n) return;
      if (!r.reroute) {
        logLine(r.warning, "reroute");
        setBanner((b) => ({ ...(b || {}), reroute: true, arrow: "warn", dist: "No bike", text: r.warning, then: "" }));
        n.rerouteUntil = performance.now() + 6000;
        setNearDock("pick");
        return;
      }
      applyStartPlan(n, t, r);
    } catch (err) {
      if (nav.current !== n) return;
      logLine(`Couldn't find another dock: ${err.message}`, "reroute");
      setNearDock("pick");
    } finally {
      n.busy = false;
    }
  }

  // A new pick-up dock (from "No bike" or the walking check): new walk, ride and drop-off; save it.
  function applyStartPlan(n, t, r) {
    const p = {
      ...r.plan,
      origin: t.plan.origin,
      destination: { ...r.plan.destination, label: t.plan.destination.label },
    };
    trip.current = { ...t, base: p, plan: p, end: p.end_dock, routes: { [p.end_dock.station_id]: p.route.slice(1) } };
    guideRef.current = createGuide(p.route[1], p.end_dock);   // the bike leg changed with the new pick-up dock
    n.legs = [
      prepLeg(p.route[0], `Pick up a bike at ${p.start_dock.name}`),
      prepLeg(p.route[1], `Dock your bike at ${p.end_dock.name}`),
      prepLeg(p.route[2], `You've arrived at ${p.destination.label || "your destination"}`),
    ];
    n.i = 0;
    n.d = 0;
    n.atDock = false;
    n.answered = null;
    n.rerouteUntil = performance.now() + 3500;
    setBanner((b) => ({ ...(b || {}), reroute: true, arrow: "reroute", dist: "Rerouting", text: r.reason, then: "" }));
    logLine(`Rerouted: ${r.reason}`, "reroute");
    showRerouteCard("pick", p.start_dock, r.reason);
    logRedNotes(p.route[1]);
    setPlan(p);
    redrawNav();
    setLink(gmapsHref({ lat: n.pos[0], lon: n.pos[1] }, p.start_dock, "walking"));
    saveRide(trip.current, n);
  }

  // While walking to the pick-up dock: every 30 s, keep it or switch (same rule as the drop-off check;
  // a switch for time alone is confirmed with Google, and the drop-off is kept).
  async function checkStart() {
    const n = nav.current;
    const t = trip.current;
    n.lastStartCheck = performance.now();
    n.checkingStart = true;
    try {
      const r = await post("/api/reroute-start", {
        route_options: optionsRef.current,
        position: { lat: n.pos[0], lon: n.pos[1] },
        station_id: t.plan.start_dock.station_id,
        destination: t.destination,
        exclude: n.reported,
        walking: true,
        end_id: t.end.station_id,     // the drop-off the rider is heading for (maybe picked by hand): kept
      });
      // Skip if the ride ended, the rider reached the dock, or "No bike" already moved them meanwhile.
      if (nav.current !== n || n.i !== 0 || n.atDock || n.busy || trip.current !== t) return;
      if (r.reroute) applyStartPlan(n, t, r);
    } catch (err) {
      if (nav.current === n) logLine(`Couldn't check your pick-up dock: ${err.message}`, "reroute");
    } finally {
      n.checkingStart = false;
    }
  }

  // At the drop-off dock the rider tapped "Dock is full": reroute now, and never offer it again.
  function dockFull() {
    const n = nav.current;
    if (!n || n.busy) return;
    checkIn(dockAnswer(trip.current, "drop", "no", false));
    const id = trip.current.end.station_id;
    if (!n.reported.includes(id)) n.reported.push(id);
    n.dockFull = true;
    setNearDock(null);
    saveRide(trip.current, n);
  }

  // "Got a bike" / "End ride": the rider is through this dock; the next leg starts.
  function dockDone() {
    const n = nav.current;
    if (!n) return;
    checkIn(dockAnswer(trip.current, n.i === 0 ? "pick" : "drop", "yes", false));
    n.answered = n.i === 0 ? trip.current.plan.start_dock.station_id : trip.current.end.station_id;
    n.atDock = false;
    setNearDock(null);
    nextLeg(n);
  }

  // The rider is through the current leg (tapped a dock button, walked/rode on past the dock, or reached
  // the end of a leg with no dock).
  function nextLeg(n) {
    logLine(`${n.legs[n.i].endLabel}.`);
    if (n.i === n.legs.length - 1) {
      finishNav(n.legs[n.i]);
      return;
    }
    n.i += 1;
    n.d = 0;
    n.lastOffRoute = -Infinity;
    redrawNav();
    saveRide(trip.current, n);
  }

  // A walking leg (to the pick-up dock, or from the drop-off) more than OFF_ROUTE_M off: new directions
  // from here. The bike leg is handled by the spoken guide (applyGuide), as before.
  async function refetchWalk() {
    const n = nav.current;
    const t = trip.current;
    if (!n?.pos || n.refetching || n.own) return;
    n.refetching = true;
    n.lastOffRoute = performance.now();
    const i = n.i;
    const to = i === 0 ? { lat: t.plan.start_dock.lat, lon: t.plan.start_dock.lon } : t.destination;
    try {
      const r = await post("/api/walk-route", { origin: { lat: n.pos[0], lon: n.pos[1] }, destination: to });
      if (nav.current !== n || n.i !== i || !r.route?.[0]) return;
      n.legs = n.legs.map((l, k) => (k === i ? prepLeg(r.route[0], l.endLabel) : l));
      n.d = 0;
      logLine("You left the route: new directions from here.", "reroute");
      redrawNav();
      saveRide(t, n);
    } catch (err) {
      if (nav.current === n) logLine(`Couldn't get new directions: ${err.message}`, "reroute");
    } finally {
      n.refetching = false;
    }
  }

  async function checkDock() {
    const n = nav.current;
    if (!n?.pos) return;
    n.checking = true;
    n.lastCheck = performance.now();
    const full = n.dockFull;
    n.dockFull = false;
    if (full) n.busy = true;
    try {
      const r = await post("/api/reroute", {
        route_options: optionsRef.current,
        position: { lat: n.pos[0], lon: n.pos[1] },
        station_id: trip.current.end.station_id,
        destination: trip.current.destination,
        dock_full: full,
        exclude: n.reported,
      });
      if (nav.current !== n) return;
      if (r.reroute) applyReroute(r);
      else {
        const note = r.warning || "";
        // Open docks now AND the % when the rider gets there: "0 open" alone next to "Keep going" reads
        // as a contradiction (the model expects a dock to free up by then).
        const then = r.chance_open == null ? "" : `, ${r.chance_open}% chance of room when you get there`;
        logLine(`Checked ${trip.current.end.name}: ${r.docks_now} open now${then}. ${note || "Keep going."}`);
        // Very low dock: a banner the first time, and again only when the % (the text) changes.
        if (note && note !== n.notice) {
          n.rerouteUntil = performance.now() + 6000;
          setBanner((b) => ({ ...(b || {}), reroute: true, arrow: "warn", dist: "Your dock", text: note, then: "" }));
        }
        n.notice = note || null;
        if (full) setNearDock("drop");      // nowhere else: let the rider end the ride here
      }
    } catch (err) {
      if (nav.current !== n) return;
      logLine(`Dock check failed: ${err.message}`);
      if (full) setNearDock("drop");        // show the buttons again so the rider can retry
    } finally {
      if (full) n.busy = false;
      if (nav.current) nav.current.checking = false;
    }
  }

  // Runs every second and on every GPS fix. The rider's position is the phone's (n.gps).
  function navTick() {
    const n = nav.current;
    if (!n || !n.timer) return;
    const now = performance.now();
    const t = trip.current;
    let leg = n.legs[n.i];

    if (!n.gps) {
      setBanner({
        reroute: !!n.gpsError,
        arrow: n.gpsError ? "warn" : "dock",
        dist: n.gpsError ? "No location" : "Finding you…",
        text: n.gpsError || "Waiting for your phone's GPS.",
        then: "",
        eta: "",
        left: "",
        leg: leg.mode,
      });
      return;
    }
    n.pos = n.gps;

    // Citi Bike: near the pick-up or drop-off dock, show "Got a bike" / "No bike" or "End ride" /
    // "Dock is full". Walked or rode well past it without tapping: take it that they're through it.
    if (!n.own && n.i < 2) {
      const dock = n.i === 0 ? t.plan.start_dock : t.end;
      const away = meters(n.pos, [dock.lat, dock.lon]);
      const near = Math.max(AT_DOCK_M, Math.min(n.accuracy, 60));
      if (!n.atDock && n.answered !== dock.station_id && !n.busy && !n.dockFull && away < near) {
        n.atDock = true;
        n.reachedDock = dock.station_id;
        setNearDock(n.i === 0 ? "pick" : "drop");
      } else if (n.reachedDock === dock.station_id && !n.busy && !n.dockFull && away > LEFT_DOCK_M) {
        n.atDock = false;
        n.reachedDock = null;
        n.answered = dock.station_id;
        setNearDock(null);
        nextLeg(n);
        if (!nav.current?.timer) return;
        leg = n.legs[n.i];
      }
    } else if (meters(n.pos, leg.pts[leg.pts.length - 1]) < Math.max(ARRIVED_M, Math.min(n.accuracy, 50))) {
      nextLeg(n);   // the destination (or, on My bike, the parking spot)
      if (!nav.current?.timer) return;
      leg = n.legs[n.i];
    }

    const snap = snapToLeg(leg, n.pos);
    n.d = snap.d;
    const heading = n.heading ?? bearing(leg.pts[0], leg.pts[leg.pts.length - 1]);
    moveTracker(n.pos, heading, true);
    const offRoute = snap.off > Math.max(OFF_ROUTE_M, n.accuracy) && !n.atDock;
    if (offRoute && leg.mode !== "BICYCLE" && !n.busy && now - n.lastOffRoute > REROUTE_EVERY_MS) refetchWalk();

    const next = leg.turns.find((x) => x.at > n.d + 3 && x.maneuver !== "DEPART");
    const ahead = next ? next.at - n.d : leg.total - n.d;
    const after = next ? leg.turns[leg.turns.indexOf(next) + 1] : null;
    let secondsLeft = (1 - n.d / leg.total) * leg.seconds;
    for (let k = n.i + 1; k < n.legs.length; k++) secondsLeft += n.legs[k].seconds;
    const secondsAll = n.legs.reduce((sum, l) => sum + l.seconds, 0) || 1;
    pushShare(n.pos, { heading, seconds_left: Math.round(secondsLeft), leg: n.i }, SHARE_GPS_MS);
    const stale = now - n.lastFix > GPS_STALE_MS;

    setBanner((b) => {
      const base = {
        reroute: false,
        arrow: bannerIcon(next, n.i === n.legs.length - 1),
        dist: ahead < 15 ? "Now" : `In ${distance(ahead)}`,
        text: next ? next.text : leg.endLabel,
        then: stale ? "GPS signal lost. Keep the screen on."
          : next && ahead < 250 ? (after ? `Then: ${after.text}` : `Then: ${leg.endLabel}`) : "",
        eta: `Arrive ${clock(secondsLeft / 60)}`,
        left: `· ${mins(secondsLeft / 60)} left`,
        leg: leg.mode,
        progress: Math.min(1, Math.max(0, 1 - secondsLeft / secondsAll)),
      };
      if (now <= n.rerouteUntil && b?.reroute) {
        return { ...base, reroute: true, arrow: b.arrow, dist: b.dist, text: b.text, then: "" };
      }
      return base;
    });

    if (!n.own && n.i === 0 && !n.atDock && !n.busy && !n.checkingStart && now - n.lastStartCheck > START_CHECK_MS) {
      checkStart();
    }
    if (!n.own && leg.mode === "BICYCLE" && !n.checking && (now - n.lastCheck > 15000 || n.dockFull)) {
      checkDock();
    }
    if (leg.mode === "BICYCLE" && n.fresh) {
      n.fresh = false;
      const ev = notePosition(guideRef.current, n.pos[0], n.pos[1], { accuracy: n.accuracy, trusted: false });
      applyGuide(ev, n.pos);
    }
    if (now - n.lastSave > SAVE_EVERY_MS) {
      n.lastSave = now;
      saveRide(t, n);
    }
  }

  // saved: a ride brought back from localStorage after a reload.
  function createNav(saved) {
    const t = trip.current;
    if (isOwn(t?.plan) && t.plan.route?.length) {
      // My bike: one bike leg to the destination; no dock checks or dock buttons.
      const p = t.plan;
      return {
        own: true,
        version: saved ? saved.nav.version || 0 : 0,   // bumps on each reroute (Share my ETA sends the new line)
        legs: saved ? saved.nav.legs : ownLegs(p),
        i: 0,
        d: saved ? saved.nav.d : 0,
        last: performance.now(),
        ...GPS_FIELDS(),
        lastSave: 0,
        checking: false,
        atDock: false,
        busy: false,
        reported: [],
        answered: null,
        rerouteUntil: 0,
        origin: saved ? saved.nav.origin : p.origin,
      };
    }
    if (!t?.plan?.route || t.plan.route.length < 3) return null;
    const p = t.plan;
    return {
      legs: saved ? saved.nav.legs : [
        prepLeg(p.route[0], `Pick up a bike at ${p.start_dock.name}`),
        prepLeg(p.route[1], `Dock your bike at ${p.end_dock.name}`),
        prepLeg(p.route[2], `You've arrived at ${p.destination.label || "your destination"}`),
      ],
      i: saved ? saved.nav.i : 0,
      d: saved ? saved.nav.d : 0,
      last: performance.now(),
      ...GPS_FIELDS(),
      lastCheck: -Infinity,         // a resumed ride checks its drop-off dock straight away
      lastStartCheck: saved ? -Infinity : performance.now(),   // ...and its pick-up dock; a new plan is fresh
      checkingStart: false,
      lastSave: 0,
      checking: false,
      dockFull: false,
      atDock: false,
      busy: false,
      reported: saved ? [...(saved.nav.reported || [])] : [],   // station ids tapped "No bike" / "Dock is full"
      answered: saved ? saved.nav.answered : null,
      rerouteUntil: 0,
      origin: saved ? saved.nav.origin : p.origin,
    };
  }

  function ensureNav() {
    if (!nav.current) nav.current = createNav();
  }

  function applyGuide(ev, pos) {
    if (!ev?.heard) return;
    const guide = guideRef.current;
    if (ev.say && (ev.offRoute || ev.arrived || guide?.started)) say(ev.say);
    else if (guide && !guide.started && ev.near) say(routeStartLine(guide));
    if (ev.arrived) setDockArrived(true);
    if (!ev.offRoute || !pos) return;
    ensureNav();
    const n = nav.current;
    if (n && !n.checking) {
      n.pos = pos;
      if (n.own) ownReroute();
      else checkDock();
    }
  }

  // My bike, off the route: a new route from where the rider is, with the same route options.
  async function ownReroute() {
    const n = nav.current;
    const t = trip.current;
    if (!n?.pos || !t?.plan) return;
    n.checking = true;
    try {
      const r = await post("/api/own-bike", {
        route_options: optionsRef.current,
        origin: { lat: n.pos[0], lon: n.pos[1] },
        destination: t.plan.destination,
        ...(ownPark(t.plan) ? { park_id: ownPark(t.plan).id } : {}),
        weather: false,
      });
      if (nav.current !== n) return;
      const leg = r.route?.[0];
      if (!leg) return;
      const now = { ...t.plan, parking: r.parking };
      n.legs = ownLegs(now, r.route);
      n.i = 0;
      n.d = 0;
      n.version = (n.version || 0) + 1;
      n.rerouteUntil = performance.now() + 3500;
      setBanner((b) => ({ ...(b || {}), reroute: true, arrow: "reroute", dist: "Rerouting", text: "New route from here.", then: "" }));
      logLine("Off the route: new route from here.", "reroute");
      logRedNotes(leg);
      guideRef.current = createGuide(leg, ownEnd(now));
      say(routeRerouteLine(guideRef.current));
      redrawNav();
      setLink(gmapsHref({ lat: n.pos[0], lon: n.pos[1] }, t.plan.destination));
      saveRide(t, n);
    } catch (err) {
      if (nav.current === n) logLine(`Couldn't find a new route: ${err.message}`);
    } finally {
      if (nav.current) nav.current.checking = false;
    }
  }

  // saved: a ride brought back from localStorage after a reload.
  function startNav(saved) {
    armSpeech();
    const t = trip.current;
    if (!t) return;
    if (nav.current?.timer) return;
    setLeaveIn(0);   // a ride starts now; the next plan is for now too
    // A resumed ride always rebuilds from what was saved; otherwise reuse a nav that GPS guidance created.
    if (saved || !nav.current) nav.current = createNav(saved);
    if (!nav.current) return;
    if (!guideRef.current || guideRef.current.arrived) {
      guideRef.current = nav.current.own
        ? createGuide(nav.current.legs[0], ownEnd(t.plan))
        : createGuide(t.plan.route[1], t.end);
    }
    setLog([]);
    setNavigating(true);
    setArrived(false);
    setDockArrived(false);
    setNearDock(null);
    logLine(saved ? "Ride resumed after the page reloaded." : "Navigation started.");
    if (saved) {
      redrawNav();
      setLink(nav.current.own ? gmapsHref(t.plan.origin, t.plan.destination) : gmapsHref(t.plan.start_dock, t.end));
    } else {
      say(routeStartLine(guideRef.current));
    }
    if (lastFix.current && !nav.current.gps && performance.now() - lastFixAt.current < 15000) {
      nav.current.gps = lastFix.current;
      nav.current.lastFix = performance.now();
    }
    if (!navigator.geolocation?.watchPosition) {
      nav.current.gpsError = "This browser can't share your location, so navigation can't follow you.";
    }
    nav.current.timer = setInterval(navTick, 1000);
    navTick();
    navEl.current?.scrollIntoView({ behavior: "smooth" });
  }

  function toggleAudio() {
    armSpeech();
    const next = !audioRef.current;
    audioRef.current = next;
    setAudioOn(next);
    try { localStorage.setItem("tandem-audio", next ? "1" : "0"); } catch { /* ignore */ }
    if (!next) {
      try { window.speechSynthesis?.cancel(); } catch { /* ignore */ }
      return;
    }
    if (guideRef.current && !guideRef.current.started) say(routeStartLine(guideRef.current));
    else if (lastLine) speak(lastLine);
  }

  function repeatLast() {
    armSpeech();
    if (lastLine) speak(lastLine);
  }

  // ---- Share my ETA (share.js; the friend's page is ShareView.jsx) ----

  // The friend's "Biking to ...": the drop-off dock, or on My bike the parking spot (or the destination).
  const shareEnd = (t) => (isOwn(t.plan) ? ownPark(t.plan) : t.end || t.plan.end_dock);

  const routeKey = () => (isOwn(trip.current?.plan)
    ? `own>${nav.current?.version || 0}`
    : `${trip.current?.plan?.start_dock?.station_id}>${trip.current?.end?.station_id}`);

  // The route as the rider will follow it now, and where on it they are. My bike: the friend's line
  // leaves out the start of the very first route (the rider's door); a reroute starts mid-ride.
  function shareRoute() {
    const n = nav.current;
    const r = n?.legs?.length ? { legs: n.legs, leg: n.i } : { legs: trip.current?.plan?.route || [], leg: 0 };
    return isOwn(trip.current?.plan) && !n?.version ? { ...r, legs: hideStart(r.legs) } : r;
  }

  function secondsLeftNow() {
    const n = nav.current;
    if (!n?.timer) return (plan?.total_minutes ?? 0) * 60;
    let left = (1 - n.d / n.legs[n.i].total) * n.legs[n.i].seconds;
    for (let k = n.i + 1; k < n.legs.length; k++) left += n.legs[k].seconds;
    return left;
  }

  // Send where the rider is, at most every `everyMs` (at once after a reroute or on arrival).
  // Called from navTick and the GPS watch, so it reads refs only.
  function pushShare(pos, extra, everyMs) {
    const s = shareRef.current;
    if (!s || !pos) return;
    const now = Date.now();
    const key = routeKey();
    const rerouted = key !== shareSent.current.route;
    if (!rerouted && !extra.arrived && now - shareSent.current.at < everyMs) return;
    shareSent.current = { at: now, route: key };
    const t = trip.current;
    const body = { lat: pos[0], lon: pos[1], ...extra };
    if (rerouted && t?.plan) {
      Object.assign(body, routeUpdate({ ...shareRoute(), startDock: t.plan.start_dock, endDock: shareEnd(t) }), extra.leg == null ? {} : { leg: extra.leg });
    }
    sendPosition(s, body).then((result) => {
      if (shareRef.current !== s || (result !== "ended" && result !== "arrived")) return;
      shareRef.current = null;
      setSharing(null);
      setShareMsg(result === "arrived"
        ? "You've arrived. Your link shows that for 30 minutes, then stops working."
        : "Your live link has ended.");
    });
  }

  async function handOver(s) {
    const text = `Follow my ${isOwn(trip.current?.plan) ? "bike" : "Citi Bike"} ride live. I should get there around ${clock(secondsLeftNow() / 60)}.`;
    const how = await offerLink(shareUrl(s), text);
    setShareMsg(how === "copied" ? "Link copied. Paste it to whoever you're meeting."
      : how === "shared" ? "Link sent. It stops working when you arrive."
        : how === "failed" ? `Copy this link: ${shareUrl(s)}` : "");
  }

  async function startShare() {
    const t = trip.current;
    if (!t?.plan || shareBusy) return;
    setShareBusy(true);
    setShareMsg("");
    try {
      const n = nav.current;
      const s = await createShare({
        ...shareRoute(),
        destination: t.plan.destination,
        startDock: t.plan.start_dock,
        endDock: shareEnd(t),
        arriveAt: Date.now() / 1000 + secondsLeftNow(),
        position: n?.pos || lastFix.current,
      });
      shareSent.current = { at: Date.now(), route: routeKey() };
      shareRef.current = s;
      setSharing(s);
      await handOver(s);
    } catch (err) {
      setShareMsg(err.message || "Couldn't make a link right now.");
    } finally {
      setShareBusy(false);
    }
  }

  function stopShare(note = "Stopped sharing. The link no longer works.") {
    const s = shareRef.current;
    shareRef.current = null;
    setSharing(null);
    setShareMsg(note);
    endShare(s);
  }

  gpsRef.current = (pos) => {
    const n = nav.current;
    if (n?.timer) {
      const at = [pos.coords.latitude, pos.coords.longitude];
      const h = pos.coords.heading;
      if (Number.isFinite(h) && (pos.coords.speed ?? 0) > 0.5) n.heading = h;
      else if (n.gps && meters(n.gps, at) > 5) n.heading = bearing(n.gps, at);
      n.gps = at;
      n.accuracy = pos.coords.accuracy || 0;
      n.lastFix = performance.now();
      n.fresh = true;
      n.gpsError = null;
      lastFix.current = at;
      lastFixAt.current = performance.now();
      navTick();
      return;
    }
    lastFix.current = [pos.coords.latitude, pos.coords.longitude];
    lastFixAt.current = performance.now();
    const heading = Number.isFinite(pos.coords.heading) ? pos.coords.heading : undefined;
    pushShare(lastFix.current, { heading }, SHARE_GPS_MS);
    const ev = notePosition(guideRef.current, pos.coords.latitude, pos.coords.longitude, {
      accuracy: pos.coords.accuracy,
      trusted: false,
    });
    applyGuide(ev, [pos.coords.latitude, pos.coords.longitude]);
  };

  // Read-only view of the ride for the screen tests' fake GPS rider (tests/e2e/specs/helpers.js).
  window.__tandemRide = () => {
    const n = nav.current;
    return n?.timer ? { legs: n.legs, i: n.i, own: !!n.own } : null;
  };

  gpsErrorRef.current = (err) => {
    const n = nav.current;
    if (!n?.timer) return;
    n.gpsError = err.code === 1
      ? "Location is off for this site. Turn it on in your browser settings to navigate."
      : "Can't get your location right now. Keep the screen on and go outside if you can.";
    if (!n.gps) navTick();
  };

  const end = trip.current?.end || plan?.end_dock;
  const base = trip.current?.base || plan;
  const own = isOwn(plan);   // My bike: one bike leg, no docks
  // Server order: the suggested dock, then the rest best first (expected time; near-ties by %, then walk).
  // Each dock once, whatever the server sends (a dock listed twice showed two "Suggested" ticks).
  // A My bike plan has no docks (no end_dock), so skip missing ones before reading station_id.
  const endDocks = base
    ? [base.end_dock, ...(base.other_end_docks || []), ...(base.sure_end_dock ? [base.sure_end_dock] : [])]
        .filter(Boolean)
        .filter((d, i, all) => all.findIndex((x) => x.station_id === d.station_id) === i)
    : [];
  const destName = plan?.destination.label || "your destination";
  const route = plan?.route || [];

  const fromName = plan?.origin?.label || origin || "Start";
  const atDockName = nearDock === "pick" ? plan?.start_dock?.name : end?.name;
  const legLabel = banner?.leg === "BICYCLE" ? "Biking" : banner?.leg === "WALK" ? "Walking" : "";
  const LegIcon = banner?.leg === "BICYCLE" ? Bike : Footprints;
  const VoiceIcon = audioOn ? Volume2 : VolumeX;
  const locating = origin === "Finding you…";
  // Plan ahead: a plan for later counts its times from when the rider leaves, not from now.
  const lead = plan?.leave_in_minutes || 0;
  const leaveAt = lead ? (plan.planned_at || Date.now()) + lead * 60000 : null;
  const arrive = (m) => (leaveAt ? atClock(leaveAt + m * 60000) : clock(m));
  const shell = ["app", plan && "has-plan", navigating && "is-nav", navigating && nearDock && "has-sheet"]
    .filter(Boolean).join(" ");

  return (
    <div className={shell}>
      {themeNote ? (
        <div className="theme-note" role="status" key={themeNote.key}>{themeNote.text}</div>
      ) : null}
      <header className="topbar">
        <h1 className="brand">
          <BrandMark />
          Tandem
        </h1>
        <div className="topbar-actions">
          <span id="live-status" data-state={liveStatus.state} data-tip={liveStatus.text} data-tip-pos="below">
            <span className="live-dot" aria-hidden="true" />
            <span aria-hidden="true">
              {liveStatus.word}
              {liveStatus.age ? <span className="live-long"> · {liveStatus.age}</span> : null}
            </span>
            <span className="sr-only">{liveStatus.text}</span>
          </span>
          <button
            type="button"
            id="audio-toggle"
            aria-pressed={audioOn}
            aria-label="Spoken directions"
            data-tip={audioOn ? "Spoken directions are on" : "Spoken directions are off"}
            data-tip-pos="below-end"
            onClick={toggleAudio}
          >
            <VoiceIcon size={16} aria-hidden="true" />
            <span className="voice-label">{audioOn ? "Voice on" : "Voice off"}</span>
          </button>
        </div>
      </header>

      <main className="layout">
        <section id="live-planner" className="panel" aria-label="Trip planner">
          <div className="planner" hidden={navigating}>
            <h2 className="planner-title">Where to?</h2>
            <TripsRow trips={trips} onUse={planSavedTrip} onRemove={removeTrip} busyId={tripBusy} disabled={busy} />
            {tripNote ? (
              <p id="trip-note" className="trip-note" role="status" key={tripNote.text}>
                <span>{tripNote.text}</span>
                {tripNote.undo ? (
                  <button type="button" id="trip-undo" className="trip-undo" onClick={tripNote.undo}>Undo</button>
                ) : null}
              </p>
            ) : null}
          </div>
          <form id="plan" className="search" onSubmit={onSubmit} hidden={navigating} noValidate>
            <div className="fields">
              <span className="rail" aria-hidden="true" />
              <div className="field field-origin">
                <span className="field-marker" aria-hidden="true"><span className="marker-origin" /></span>
                <div className="field-body">
                  <label htmlFor="o-addr" className="field-label">From</label>
                  <AddressField
                    id="o-addr"
                    value={origin}
                    onValue={(v) => {
                      setOrigin(v);
                      if (v !== "Current location") {
                        here.current = null;
                        setLocated(false);
                      }
                    }}
                    pickedRef={originPicked}
                    placeholder="Your address"
                    className={located ? "located" : undefined}
                    spoken={spoken.origin}
                  />
                </div>
                <div className="field-actions">
                  {speechOk ? (
                    <button
                      type="button"
                      id="o-speak"
                      className={`icon-btn mic${listening === "origin" ? " listening" : ""}`}
                      aria-pressed={listening === "origin"}
                      aria-label={listening === "origin" ? "Stop listening" : "Say where you're starting from"}
                      data-tip={listening === "origin" ? "Listening… say “stop” when done" : "Speak your start"}
                      onClick={() => toggleListening("origin")}
                    >
                      <Mic size={18} aria-hidden="true" />
                    </button>
                  ) : null}
                  <button
                    type="button"
                    id="o-locate"
                    className="icon-btn"
                    aria-label="Use my location"
                    data-tip="Use my location"
                    onClick={locate}
                  >
                    {locating
                      ? <LoaderCircle size={18} className="spin" aria-hidden="true" />
                      : <LocateFixed size={18} aria-hidden="true" />}
                  </button>
                </div>
              </div>
              <button type="button" id="swap" aria-label="Swap start and destination" data-tip="Swap" onClick={swapEnds}>
                <ArrowUpDown size={14} aria-hidden="true" />
              </button>
              <div className="field field-dest">
                <span className="field-marker" aria-hidden="true"><span className="marker-dest" /></span>
                <div className="field-body">
                  <label htmlFor="d-addr" className="field-label">To</label>
                  <AddressField
                    id="d-addr"
                    value={destination}
                    onValue={(value) => {
                      setDestination(value);
                      setHomeNotice("");
                    }}
                    pickedRef={destPicked}
                    placeholder="Where are you going?"
                    required
                    spoken={spoken.destination}
                  />
                </div>
                <div className="field-actions">
                  {speechOk ? (
                    <button
                      type="button"
                      id="d-speak"
                      className={`icon-btn mic${listening === "destination" ? " listening" : ""}`}
                      aria-pressed={listening === "destination"}
                      aria-label={listening === "destination" ? "Stop listening" : "Say where you're going"}
                      data-tip={listening === "destination" ? "Listening… say “stop” when done" : "Speak your destination"}
                      onClick={() => toggleListening("destination")}
                    >
                      <Mic size={18} aria-hidden="true" />
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
            <div className="home-shortcut">
              {home ? (
                <>
                  <button type="button" id="home-shortcut" className="home-button" onClick={goHome}>
                    <House size={16} aria-hidden="true" />
                    To home
                  </button>
                  {destination.trim() && destination.trim() !== home.label ? (
                    <button type="button" id="save-home" className="home-update" onClick={rememberHome}>
                      Update home
                    </button>
                  ) : null}
                </>
              ) : (
                <button
                  type="button"
                  id="save-home"
                  className="home-button"
                  disabled={!destination.trim()}
                  onClick={rememberHome}
                >
                  <House size={16} aria-hidden="true" />
                  Save destination as home
                </button>
              )}
              <button
                type="button"
                id="saved-places-toggle"
                className="home-button"
                aria-expanded={placesOpen}
                aria-controls="saved-places-panel"
                onClick={togglePlaces}
              >
                <MapPin size={16} aria-hidden="true" />
                My places{savedPlaces.length ? ` (${savedPlaces.length})` : ""}
              </button>
              <span className="home-notice" role="status">{homeNotice}</span>
            </div>
            {placesOpen ? (
              <div id="saved-places-panel">
                <div className="saved-places-head">
                  <div>
                    <strong>Saved places</strong>
                    <span>Kept on this device</span>
                  </div>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label="Close saved places"
                    onClick={() => setPlacesOpen(false)}
                  >
                    <X size={16} aria-hidden="true" />
                  </button>
                </div>
                {savedPlaces.length ? (
                  <ul className="saved-places-list">
                    {savedPlaces.map((place) => (
                      <li key={place.id}>
                        <button type="button" className="saved-place-use" onClick={() => useSavedPlace(place)}>
                          <span className="saved-place-label">{place.label}</span>
                          <span className="saved-place-address">{place.address}</span>
                        </button>
                        <button
                          type="button"
                          className="saved-place-remove"
                          aria-label={`Remove ${place.label}`}
                          onClick={() => removeSavedPlace(place.id)}
                        >
                          <Trash2 size={15} aria-hidden="true" />
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="saved-places-empty">Save places such as Work, Gym or School for one-tap trips.</p>
                )}
                <div className="save-place">
                  <strong>Save a place</strong>
                  <div className="save-place-fields">
                    <input
                      id="place-label"
                      value={placeLabel}
                      maxLength={30}
                      placeholder="Label, e.g. Work"
                      aria-label="Place label"
                      onChange={(event) => setPlaceLabel(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") {
                          event.preventDefault();
                          rememberPlace();
                        }
                      }}
                    />
                    <AddressField
                      id="place-address"
                      value={placeAddress}
                      placeholder="Street address"
                      ariaLabel="Place address"
                      onValue={setPlaceAddress}
                      pickedRef={placePicked}
                    />
                  </div>
                  <div className="save-place-action">
                    <button
                      type="button"
                      id="save-place"
                      className="btn btn-secondary btn-sm"
                      disabled={!placeAddress.trim() || !placeLabel.trim()}
                      onClick={rememberPlace}
                    >
                      <Plus size={15} aria-hidden="true" />
                      Save
                    </button>
                  </div>
                </div>
              </div>
            ) : null}
            <RideMode value={rideMode} onChange={changeMode} disabled={navigating} />
            <LeaveWhen value={leaveIn} onChange={changeLeave} disabled={navigating} />
            <RouteOptions value={routeOptions} onChange={changeOptions} locked={navigating} />
            <div className="search-cta">
              <button type="submit" id="go" className="btn btn-primary btn-lg" disabled={busy}>
                {busy ? (
                  <>
                    <LoaderCircle size={18} className="spin" aria-hidden="true" />
                    {rideMode === "own" ? "Finding your route…" : "Checking docks…"}
                  </>
                ) : (
                  <>
                    {leaveIn ? `Plan for ${clock(leaveIn)}` : "Plan my ride"}
                    <ArrowRight size={18} aria-hidden="true" />
                  </>
                )}
              </button>
            </div>
          </form>

          <div className="ride-summary" hidden={!navigating}>
            <span className="from">{fromName}</span>
            <ArrowRight size={15} aria-hidden="true" />
            <span className="to">{destName}</span>
          </div>

          <div id="plan-error" className="callout callout-poor" role="alert" hidden={!error}>
            <TriangleAlert size={18} aria-hidden="true" />
            <span className="callout-body">{error}</span>
          </div>

          {busy && !plan ? <PlanSkeleton /> : null}

          {plan ? (
            <div id="plan-result" ref={resultEl} aria-busy={busy}>
              <div id="nav" ref={navEl} className={banner?.reroute ? "reroute" : ""} hidden={!navigating || !banner}>
                <div id="nav-main">
                  <div id="nav-arrow" className={banner?.arrow === "arrive" || banner?.arrow === "warn" ? banner.arrow : undefined}>
                    <ManeuverIcon kind={banner?.arrow} size={32} />
                  </div>
                  <div className="nav-copy">
                    <div id="nav-dist">{banner?.dist}</div>
                    <div id="nav-text" aria-live="polite">{banner?.text}</div>
                  </div>
                  <button type="button" id="stop-nav" hidden={!navigating} onClick={stopNav}>
                    {arrived ? <Check size={14} aria-hidden="true" /> : <X size={14} aria-hidden="true" />}
                    {arrived ? "Done" : "End"}
                  </button>
                </div>
                {/* Always there (empty when there's no next step), so the card keeps its height and the
                    buttons below don't jump under the rider's thumb. */}
                <div id="nav-then" className={banner?.then ? undefined : "empty"} aria-hidden={!banner?.then}>
                  <CornerDownRight size={15} aria-hidden="true" />
                  <span>{banner?.then || " "}</span>
                </div>
                <div className="nav-progress" aria-hidden="true">
                  <span style={{ width: `${Math.round((banner?.progress ?? 0) * 100)}%` }} />
                </div>
                <div id="nav-foot">
                  <span id="nav-leg">
                    {legLabel ? <LegIcon size={16} aria-hidden="true" /> : null}
                    {legLabel}
                  </span>
                  <span className="nav-eta">
                    <strong id="nav-eta">{banner?.eta}</strong>
                    <span id="nav-left">{banner?.left}</span>
                  </span>
                  {navigating ? (
                    <button
                      type="button"
                      id="repeat-instruction"
                      className="nav-repeat"
                      aria-label="Repeat last instruction"
                      data-tip="Repeat last instruction"
                      disabled={!lastLine}
                      onClick={repeatLast}
                    >
                      <Repeat2 size={16} aria-hidden="true" />
                    </button>
                  ) : null}
                </div>
              </div>

              {dockArrived && !navigating && !checkedIn && trip.current?.end ? (
                <div id="checkin" className="checkin card" role="group" aria-labelledby="checkin-title">
                  <div className="checkin-copy">
                    <strong id="checkin-title">Was there room at {trip.current.end.name}?</strong>
                    <span>One tap helps us check our % against real rides.</span>
                  </div>
                  <div className="checkin-actions">
                    {[["yes", "Yes"], ["no", "No"]].map(([outcome, label]) => (
                      <button
                        key={outcome}
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => {
                          const t = trip.current;
                          const a = dockAnswer(t, "drop", outcome, false);
                          const ahead = t.plannedAt ? (Date.now() - t.plannedAt) / 60000 : a.minutes_ahead;
                          checkIn({ ...a, minutes_ahead: ahead == null ? null : Math.min(240, Math.max(0, ahead)) });
                          setCheckedIn(true);
                        }}
                      >
                        {label}
                      </button>
                    ))}
                    <button type="button" className="btn btn-ghost" onClick={() => setCheckedIn(true)}>Skip</button>
                  </div>
                </div>
              ) : null}

              {navigating && rerouteCard ? (
                <div id="reroute-card" className="reroute-card" role="alert" key={`${rerouteCard.kind}-${rerouteCard.name}`}>
                  <div className="reroute-card-head">
                    <RefreshCw size={16} aria-hidden="true" />
                    {rerouteCard.kind === "pick" ? "New pick-up dock" : "New drop-off dock"}
                  </div>
                  <div className="reroute-card-main">
                    <div className="reroute-card-copy">
                      <strong id="reroute-dock">{rerouteCard.name}</strong>
                      <p>{rerouteCard.reason}</p>
                    </div>
                    {rerouteCard.pct != null ? (
                      <ChanceRing pct={rerouteCard.pct} label={rerouteCard.label} size={52} />
                    ) : null}
                  </div>
                  <button type="button" id="reroute-ok" className="btn btn-primary" onClick={() => setRerouteCard(null)}>
                    Got it
                  </button>
                </div>
              ) : null}

              {!navigating && lastLine ? (
                <div className="voice-strip">
                  <Volume2 size={17} aria-hidden="true" />
                  <q>{lastLine}</q>
                  <button type="button" id="repeat-instruction" className="btn btn-ghost btn-sm" onClick={repeatLast}>
                    <Repeat2 size={15} aria-hidden="true" />
                    Repeat
                  </button>
                </div>
              ) : null}

              {own ? (
                <div id="overview" className="card summary own-bike" hidden={navigating}>
                  {navigating ? null : <WeatherNote weather={base.weather} />}
                  {leaveAt ? (
                    <p id="leave-at" className="leave-at">
                      <Clock3 size={16} aria-hidden="true" />
                      <span>
                        <strong>Leaving at {atClock(leaveAt)}</strong>
                        The weather is for then.
                      </span>
                    </p>
                  ) : null}
                  <div className="eta-row">
                    <p id="eta">
                      <span className="eyebrow">Arrive around</span>
                      <Time value={arrive(plan.total_minutes)} />
                    </p>
                    <div className="eta-total">
                      <strong>{mins(plan.total_minutes)}</strong>
                      <span>on your bike</span>
                    </div>
                  </div>
                  <JourneyBar legs={route.map((leg) => ({ mode: leg.mode, minutes: leg.minutes }))} />
                  <SaveTrip ends={trip.current?.ends} trips={trips} onSave={saveTrip} />
                </div>
              ) : (
              <div id="overview" className="card summary" hidden={navigating || walking}>
                {navigating || walking ? null : <WeatherNote weather={base.weather} />}
                {leaveAt ? (
                  <p id="leave-at" className="leave-at">
                    <Clock3 size={16} aria-hidden="true" />
                    <span>
                      <strong>Leaving at {atClock(leaveAt)}</strong>
                      The % are for then. Docks are checked again live when you start.
                    </span>
                  </p>
                ) : null}
                <div className="eta-row">
                  <p id="eta">
                    <span className="eyebrow">Arrive around</span>
                    <Time value={arrive(plan.total_minutes)} />
                  </p>
                  <div className="eta-total">
                    <strong>{mins(plan.total_minutes)}</strong>
                    <span>door to door</span>
                  </div>
                </div>
                <JourneyBar
                  legs={[
                    { mode: "WALK", minutes: plan.start_dock.walk_minutes },
                    { mode: "BICYCLE", minutes: end.bike_minutes },
                    { mode: "WALK", minutes: end.walk_minutes },
                  ]}
                />
                <OddsRow pick={plan.start_dock} drop={end} />
                <RideFee fee={end.ride_fee} />
                <SaveTrip ends={trip.current?.ends} trips={trips} onSave={saveTrip} />
              </div>
              )}

              {walking || (!own && route.length < 3) ? null : (
                <div id="share-eta" className={`card share-eta${sharing ? " is-live" : ""}`}>
                  <div className="share-eta-row">
                    <div className="share-eta-copy">
                      <strong>
                        {sharing ? <span className="live-dot" aria-hidden="true" /> : null}
                        {sharing ? "Sharing your ETA live" : "Share your ETA"}
                      </strong>
                      <span>
                        {sharing
                          ? "Anyone with the link can follow this ride until you arrive."
                          : "Send a live link. It stops working when you arrive."}
                      </span>
                    </div>
                    <div className="share-eta-actions">
                      {sharing ? (
                        <>
                          <button type="button" id="share-send" className="btn btn-secondary btn-sm" onClick={() => handOver(sharing)}>
                            <Send size={15} aria-hidden="true" />
                            Send link
                          </button>
                          <button type="button" id="share-stop" className="btn btn-ghost btn-sm" onClick={() => stopShare()}>
                            Stop
                          </button>
                        </>
                      ) : (
                        <button type="button" id="share-start" className="btn btn-primary btn-sm" disabled={shareBusy} onClick={startShare}>
                          <Share2 size={15} aria-hidden="true" />
                          {shareBusy ? "Making link…" : "Share"}
                        </button>
                      )}
                    </div>
                  </div>
                  {shareMsg ? <p className="share-eta-msg" role="status">{shareMsg}</p> : null}
                </div>
              )}

              {walking ? (
                <div id="walk-overview" className="card">
                  <WeatherNote weather={base.weather} />
                  <div className="eta-row">
                    <p className="eta">
                      <span className="eyebrow">Arrive around</span>
                      <Time value={arrive(base.just_walk.minutes)} />
                    </p>
                    <div className="eta-total">
                      <strong>{mins(base.just_walk.minutes)}</strong>
                      <span>walk, no bike</span>
                    </div>
                  </div>
                  <ol className="timeline steps">
                    <Step
                      mode="WALK"
                      verb={`Walk ${mins(base.just_walk.minutes)} to`}
                      place={destName}
                      turns={trip.current?.walk?.steps}
                    />
                  </ol>
                </div>
              ) : null}

              {plan.at_risk && !walking ? (
                <div id="alert" className="callout callout-poor">
                  <TriangleAlert size={18} aria-hidden="true" />
                  <span className="callout-body">
                    Heads up: every dock near your destination has under a 50% chance of room when you arrive.
                  </span>
                </div>
              ) : null}
              {base.start_at_risk && !walking && !navigating ? (
                <div id="start-alert" className="callout callout-fair">
                  <TriangleAlert size={18} aria-hidden="true" />
                  <span className="callout-body">
                    Heads up: {base.start_dock.name} has a {base.start_dock.chance_label} chance of a bike when you get there.
                    {base.start_dock.backup ? ` If it's empty, walk on to ${base.start_dock.backup.name}.` : ""}
                  </span>
                </div>
              ) : null}
              {base.sure_end_dock && !walking && !navigating && end.station_id !== base.sure_end_dock.station_id ? (
                <div id="sure-dock" className="callout callout-good">
                  <SquareParking size={18} aria-hidden="true" />
                  <div className="callout-body">
                    {base.sure_end_dock.name} has a {base.sure_end_dock.chance_label} chance of room,{" "}
                    {mins(base.sure_end_dock.walk_minutes)} walk to {destName}.
                    <div className="callout-action">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => pickEnd(base.sure_end_dock)}
                        disabled={!!loadingDock}
                      >
                        Use {base.sure_end_dock.name}
                      </button>
                    </div>
                  </div>
                </div>
              ) : null}

              {base.just_walk && !navigating ? (
                <JustWalk
                  walk={base.just_walk}
                  bikeMinutes={base.expected_minutes}
                  chosen={walking}
                  loading={loadingWalk}
                  onPick={toggleWalk}
                />
              ) : null}

              <div className="map-wrap">
                <div className="map-slot" data-map={mapStatus}>
                  <div id="map" ref={mapEl} />
                  {mapStatus === "off" ? (
                    <div className="map-off">
                      <MapPinOff size={20} aria-hidden="true" />
                      <span>Map unavailable right now. Your route and directions still work.</span>
                    </div>
                  ) : null}
                  <div className="map-legend" aria-hidden="true">
                    <span><i className="lg lg-start" />Start</span>
                    {own && plan.parking?.chosen ? <span><i className="lg lg-drop">P</i>Bike parking</span> : null}
                    {walking || own ? null : (
                      <>
                        <span><i className="lg lg-pick"><Bike size={9} strokeWidth={3} /></i>Pick up</span>
                        <span><i className="lg lg-drop">P</i>Drop off</span>
                      </>
                    )}
                    <span><i className="lg lg-dest"><Flag size={9} strokeWidth={3} /></i>Destination</span>
                  </div>
                </div>
                <div className="map-foot">
                  <p id="beta" hidden={!route.some((leg) => leg.steps?.length)}>
                    Walking and bike directions are in beta. Watch for missing sidewalks or bike lanes.
                  </p>
                  <p id="credits">
                    Cobblestone streets © OpenStreetMap contributors. Bike lanes, pavement, closures, crashes and
                    potholes: NYC Open Data.
                  </p>
                  <a id="gmaps" href={link} target="_blank" rel="noopener">
                    Open the {walking ? "walk" : "ride"} in Google Maps
                    <ExternalLink size={14} aria-hidden="true" />
                  </a>
                </div>
              </div>

              {navigating && nearDock ? (
                <div id="at-dock" role="group" aria-labelledby="at-dock-title">
                  <div className="sheet-head">
                    <span className="sheet-icon">
                      {nearDock === "pick" ? <Bike size={22} aria-hidden="true" /> : <SquareParking size={22} aria-hidden="true" />}
                    </span>
                    <div>
                      <div className="sheet-title" id="at-dock-title">You're at {atDockName}</div>
                      <div className="sheet-sub">{nearDock === "pick" ? "Did you get a bike?" : "Is there room to dock?"}</div>
                    </div>
                  </div>
                  {nearDock === "pick" ? <UnlockLink dock={plan?.start_dock} id="unlock-at-dock" /> : null}
                  <div className="sheet-actions">
                    <button type="button" className="ok" onClick={dockDone}>
                      <Check size={19} aria-hidden="true" />
                      {nearDock === "pick" ? "Got a bike" : "End ride"}
                    </button>
                    <button type="button" className="bad" onClick={nearDock === "pick" ? noBike : dockFull}>
                      <X size={19} aria-hidden="true" />
                      {nearDock === "pick" ? "No bike" : "Dock is full"}
                    </button>
                  </div>
                </div>
              ) : null}

              {own ? (
                <section className="card itinerary" hidden={navigating} aria-labelledby="route-title">
                  <div className="card-head">
                    <h3 className="card-title" id="route-title">Your route</h3>
                    <span className="card-meta">{route.length > 1 ? "Ride · lock up · walk" : "Ride"}</span>
                  </div>
                  <ol id="steps" className="timeline">
                    <Step
                      mode="BICYCLE"
                      verb={`Bike ${mins(route[0]?.minutes)} to`}
                      place={plan.parking?.chosen?.name || destName}
                      turns={route[0]?.steps}
                    >
                      <RoadNotes leg={route[0]} />
                      <ParkingPicker parking={plan.parking} destName={destName} loadingId={loadingPark} onPick={pickParking} />
                    </Step>
                    {route[1] ? (
                      <Step mode="WALK" last verb={`Walk ${mins(route[1].minutes)} to`} place={destName} turns={route[1].steps} />
                    ) : null}
                  </ol>
                </section>
              ) : (
              <section className="card itinerary" hidden={navigating || walking} aria-labelledby="route-title">
                <div className="card-head">
                  <h3 className="card-title" id="route-title">Your route</h3>
                  <span className="card-meta">Walk · ride · walk</span>
                </div>
                <ol id="steps" className="timeline">
                  <Step
                    mode="WALK"
                    verb={`Walk ${mins(plan.start_dock.walk_minutes)} to`}
                    place={plan.start_dock.name}
                    detail={`${plan.start_dock.bikes} bikes now${plan.start_dock.ebikes ? ` (${plan.start_dock.ebikes} electric)` : ""}`}
                    turns={route[0]?.steps}
                  >
                    <StartChance dock={plan.start_dock} />
                    <UnlockLink dock={plan.start_dock} id="unlock-step" compact />
                  </Step>
                  <Step mode="BICYCLE" verb={`Bike ${mins(end.bike_minutes)} to`} place={end.name} turns={route[1]?.steps}>
                    <RoadNotes leg={route[1]} />
                    <DockPicker
                      docks={endDocks}
                      suggestedId={base.end_dock.station_id}
                      chosenId={end.station_id}
                      walkToStart={base.start_dock.walk_minutes}
                      loadingId={loadingDock}
                      onPick={pickEnd}
                      arrive={arrive}
                    />
                  </Step>
                  <Step
                    mode="WALK"
                    last
                    verb={`Walk ${mins(end.walk_minutes)} to`}
                    place={destName}
                    turns={route[2]?.steps}
                  />
                </ol>
              </section>
              )}

              <div id="nav-controls" className="ride-bar" hidden={walking || navigating}>
                <button
                  type="button"
                  id="start-nav"
                  className="btn btn-accent btn-lg"
                  hidden={navigating || walking}
                  onClick={() => startNav()}
                >
                  <Navigation2 size={18} aria-hidden="true" />
                  Start navigation
                </button>
              </div>

              <section className="card activity" hidden={!log.length} aria-labelledby="activity-title">
                <div className="card-head">
                  <h3 className="card-title" id="activity-title">Trip activity</h3>
                </div>
                <ol id="nav-log">
                  {log.map((line, i) => (
                    <li key={i} className={line.cls || undefined}>{line.text}</li>
                  ))}
                </ol>
              </section>
            </div>
          ) : null}
        </section>

        <aside className="stage" aria-label="About Tandem">
          {plan ? null : <Intro />}
        </aside>
      </main>
    </div>
  );
}
