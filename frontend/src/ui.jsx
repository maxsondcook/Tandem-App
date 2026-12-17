// Presentational pieces for the Tandem page: brand, icons, the odds ring, the journey bar and the intro.
import {
  ArrowDownLeft, ArrowDownRight, ArrowUp, ArrowUpLeft, ArrowUpRight, Bike, CornerUpLeft, CornerUpRight, Flag,
  Footprints, Gauge, MapPin, RefreshCw, Redo2, RotateCcw, RotateCw, Ship, TriangleAlert, Undo2, Volume2,
} from "lucide-react";

export function BrandMark({ className = "brand-mark" }) {
  return (
    <svg className={className} viewBox="0 0 30 30" aria-hidden="true">
      <rect width="30" height="30" rx="9" fill="var(--ink)" />
      <circle cx="11.2" cy="15" r="5.4" fill="none" stroke="var(--bg)" strokeWidth="2.6" />
      <circle cx="18.8" cy="15" r="5.4" fill="none" stroke="var(--bg)" strokeWidth="2.6" />
    </svg>
  );
}

// Google Routes maneuvers, plus the banner's own states: arrive, dock, reroute, warn.
const MANEUVERS = {
  TURN_LEFT: CornerUpLeft, TURN_RIGHT: CornerUpRight,
  TURN_SLIGHT_LEFT: ArrowUpLeft, FORK_LEFT: ArrowUpLeft, RAMP_LEFT: ArrowUpLeft,
  TURN_SLIGHT_RIGHT: ArrowUpRight, FORK_RIGHT: ArrowUpRight, RAMP_RIGHT: ArrowUpRight,
  TURN_SHARP_LEFT: ArrowDownLeft, TURN_SHARP_RIGHT: ArrowDownRight,
  UTURN_LEFT: Undo2, UTURN_RIGHT: Redo2,
  ROUNDABOUT_LEFT: RotateCcw, ROUNDABOUT_RIGHT: RotateCw,
  STRAIGHT: ArrowUp, NAME_CHANGE: ArrowUp, MERGE: ArrowUp, DEPART: ArrowUp,
  FERRY: Ship,
  arrive: Flag, dock: MapPin, reroute: RefreshCw, warn: TriangleAlert,
};

export function ManeuverIcon({ kind, size = 18, ...rest }) {
  const Icon = MANEUVERS[kind] || ArrowUp;
  return <Icon size={size} aria-hidden="true" {...rest} />;
}

export const chanceClass = (pct) => (pct >= 70 ? "good" : pct >= 40 ? "fair" : "poor");

// A ring that fills to the % chance, with the % printed in the middle.
export function ChanceRing({ pct, label, size = 46, stroke = 4.5 }) {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const value = Math.max(0, Math.min(100, Number(pct) || 0));
  const cls = chanceClass(value);
  return (
    <span className={`ring ${cls}`} style={{ width: size, height: size }}>
      <svg width={size} height={size} aria-hidden="true">
        <circle className="track" cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} />
        <circle
          className="value"
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - value / 100)}
        />
      </svg>
      <span className={`dock-pct ${cls}`}>{label}</span>
    </span>
  );
}

const round = (m) => Math.max(1, Math.round(m));

// Walk · bike · walk as one bar, each part as wide as its minutes.
export function JourneyBar({ legs }) {
  const said = legs.map((l) => `${l.mode === "BICYCLE" ? "bike" : "walk"} ${round(l.minutes)} min`).join(", ");
  return (
    <div className="journey" role="img" aria-label={said}>
      {legs.map((l, i) => {
        const bike = l.mode === "BICYCLE";
        const Icon = bike ? Bike : Footprints;
        return (
          <span key={i} className={`seg ${bike ? "seg-bike" : "seg-walk"}`} style={{ flexGrow: Math.max(1, l.minutes) }}>
            <Icon size={15} aria-hidden="true" />
            {round(l.minutes)}
            <span className="unit">min</span>
          </span>
        );
      })}
    </div>
  );
}

// "1:14 PM" -> big digits with a small AM/PM.
export function Time({ value }) {
  const m = String(value).match(/^(.*?)\s*([AaPp]\.?\s?[Mm]\.?)$/);
  if (!m) return <span className="eta-time">{value}</span>;
  return (
    <span className="eta-time">
      {m[1]}
      <span className="ampm">{m[2]}</span>
    </span>
  );
}

export function humanAge(seconds) {
  if (!(seconds >= 0)) return "";
  if (seconds < 60) return `${Math.round(seconds)}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} hr ago`;
  return `${Math.round(seconds / 86400)} d ago`;
}

// Manhattan's grid runs about 29° off north, so the art does too.
function IntroArt() {
  const streets = [];
  for (let y = -360; y <= 900; y += 36) streets.push(<line key={`s${y}`} x1="-500" y1={y} x2="1300" y2={y} />);
  const avenues = [];
  for (let x = -480; x <= 1320; x += 120) avenues.push(<line key={`a${x}`} className="ave" x1={x} y1="-500" x2={x} y2="1000" />);
  const upright = (x, y, children) => <g transform={`translate(${x} ${y}) rotate(29)`}>{children}</g>;
  const chip = (text, tone) => (
    <g transform="translate(22 -15)">
      <rect width={text.length * 7.4 + 22} height="30" rx="15" fill="var(--surface)" stroke="var(--line)" />
      <circle cx="14" cy="15" r="4" fill={tone} />
      <text x="24" y="19.5" fontSize="12.5" fontWeight="650" fill="var(--ink)" style={{ fontFamily: "var(--font-sans)" }}>
        {text}
      </text>
    </g>
  );
  return (
    // "meet" keeps the whole route in view at any size; the grid runs past the viewBox to fill the rest.
    <svg viewBox="0 0 800 500" preserveAspectRatio="xMidYMid meet" overflow="visible" aria-hidden="true">
      <g transform="rotate(-29 400 250)">
        <g className="art-grid">{streets}{avenues}</g>
        <path className="art-walk" d="M192 324 H240" />
        <path className="art-bike-casing" d="M240 324 V216 H480 V144" />
        <path className="art-bike" d="M240 324 V216 H480 V144" />
        <path className="art-walk" d="M480 144 V108 H528" />
        {upright(192, 324, <circle r="8" fill="var(--surface)" stroke="var(--map-start)" strokeWidth="4.5" />)}
        {upright(240, 324, <>
          <circle r="13" fill="var(--map-pick)" stroke="var(--surface)" strokeWidth="3" />
          {chip("Bike waiting · 95%", "var(--good)")}
        </>)}
        {upright(480, 144, <>
          <rect x="-13" y="-13" width="26" height="26" rx="8" fill="var(--map-drop)" stroke="var(--surface)" strokeWidth="3" />
          <text x="0" y="4.5" textAnchor="middle" fontSize="12.5" fontWeight="700" fill="var(--map-ring)" style={{ fontFamily: "var(--font-sans)" }}>P</text>
          {chip("Room to dock · 90%", "var(--good)")}
        </>)}
        {upright(528, 108, <circle r="9" fill="var(--map-dest)" stroke="var(--surface)" strokeWidth="3" />)}
      </g>
    </svg>
  );
}

export function Intro() {
  return (
    <div className="intro">
      <div className="intro-art">
        <IntroArt />
      </div>
      <div className="intro-text">
        <div className="intro-copy">
          <h2>Ride across the city with a dock waiting.</h2>
          <p>
            Tandem plans the walk, the ride and the dock together, using live Citi Bike data and a model that
            predicts where bikes and open docks will be when you get there.
          </p>
        </div>
        <ul className="features">
          <li className="feature">
            <span className="feature-icon"><Gauge size={18} aria-hidden="true" /></span>
            <span><strong>Dock odds before you go</strong><span>The chance of a bike at pick-up and room at drop-off, for when you arrive. When we say 90% or more, there's room 99 times in 100.</span></span>
          </li>
          <li className="feature">
            <span className="feature-icon"><RefreshCw size={18} aria-hidden="true" /></span>
            <span><strong>Rerouted mid-ride</strong><span>If your dock fills up, Tandem moves you to one with room.</span></span>
          </li>
          <li className="feature">
            <span className="feature-icon"><Volume2 size={18} aria-hidden="true" /></span>
            <span><strong>Eyes on the street</strong><span>Spoken turn-by-turn directions, so your phone stays in your pocket.</span></span>
          </li>
        </ul>
      </div>
    </div>
  );
}

// Placeholder for the first plan while it loads: the same cards in the same places, so nothing jumps.
export function PlanSkeleton() {
  const widths = ["64%", "56%", "48%"];
  return (
    <div className="plan-skeleton" role="status" aria-label="Finding your route">
      <div className="card summary">
        <span className="sk sk-line" style={{ width: 96 }} />
        <div className="eta-row">
          <span className="sk sk-time" />
          <span className="sk sk-total" />
        </div>
        <div className="journey">
          <span className="sk sk-seg" style={{ flexGrow: 1 }} />
          <span className="sk sk-seg" style={{ flexGrow: 5 }} />
          <span className="sk sk-seg" style={{ flexGrow: 1 }} />
        </div>
        <div className="trip-save"><span className="sk sk-btn" /></div>
      </div>
      <div className="sk sk-map" />
      <div className="card itinerary">
        <span className="sk sk-line sk-title" />
        {widths.map((w) => (
          <div className="sk-step" key={w}>
            <span className="sk sk-node" />
            <span className="sk-lines">
              <span className="sk sk-line" style={{ width: w }} />
              <span className="sk sk-line sk-thin" style={{ width: "34%" }} />
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
