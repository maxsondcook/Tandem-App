// Saved trips and plan ahead (docs/prd-saved-trips.md).
// A saved trip is a name plus its two ends, kept on this device only. Docks are never saved: every time
// a trip is opened it is planned fresh from live data, like a typed one.
import { useEffect, useRef, useState } from "react";
import { Bookmark, BookmarkCheck, Clock3, Pencil, Route, X } from "lucide-react";

const TRIPS_KEY = "tandem.trips.v1";
export const TRIP_LIMIT = 10;
const NAME_MAX = 40;
export const LEAVE_CHOICES = [0, 10, 20, 30];   // minutes from now; the server allows up to 30

export const atClock = (ms) => new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function validEnd(end) {
  if (!end || typeof end.label !== "string" || !end.label.trim()) return false;
  if (end.current === true) return true;
  if (typeof end.place_id === "string" && end.place_id) return true;
  if (Number.isFinite(end.lat) && Number.isFinite(end.lon)) return true;
  return typeof end.address === "string" && end.address.trim() !== "";
}

export function loadTrips() {
  try {
    const list = JSON.parse(localStorage.getItem(TRIPS_KEY) || "[]");
    if (!Array.isArray(list)) return [];
    return list.filter((t) => typeof t?.id === "string" && typeof t.name === "string" && t.name.trim()
      && validEnd(t.from) && validEnd(t.to)).slice(0, TRIP_LIMIT);
  } catch {
    return [];
  }
}

export function storeTrips(list) {
  try {
    localStorage.setItem(TRIPS_KEY, JSON.stringify(list));
    return true;
  } catch {
    return false;   // storage full or blocked: kept for this visit
  }
}

/** One end of a planned trip, as it is saved. Google picks keep only their place ID, never Google's
 *  coordinates (Google's terms allow keeping place IDs, not coordinates); "Current location" is
 *  saved as itself, so opening the trip asks for the location again. */
export function storableEnd(body, text) {
  const label = String(text || body?.label || body?.address || "").trim().slice(0, 200);
  if (body?.current) return { current: true, label: "Current location" };
  const placeId = body?.gid || body?.place_id;
  if (placeId) return { place_id: String(placeId), label };
  if (Number.isFinite(body?.lat) && Number.isFinite(body?.lon)) {
    return { lat: body.lat, lon: body.lon, label: body.label || label };
  }
  return { address: label, label };
}

/** A saved end -> the origin/destination body /api/plan takes ("Current location" is resolved first). */
export function endBody(end) {
  if (end.place_id) return { place_id: end.place_id };
  if (Number.isFinite(end.lat)) return { lat: end.lat, lon: end.lon, label: end.label };
  return { address: end.address || end.label };
}

/** What a saved end leaves in the address box's "picked" slot (nothing for a typed address). */
export function endPick(end) {
  if (end.current || end.address) return null;
  return endBody(end);
}

const endKey = (e) => (e.current ? "here"
  : e.place_id ? `p:${e.place_id}`
    : Number.isFinite(e.lat) ? `ll:${e.lat.toFixed(5)},${e.lon.toFixed(5)}`
      : `a:${(e.address || e.label).trim().toLowerCase()}`);

export const sameTrip = (a, b) => endKey(a.from) === endKey(b.from) && endKey(a.to) === endKey(b.to);
export const sameName = (a, b) => a.trim().toLowerCase() === b.trim().toLowerCase();

const shortName = (end) => (end.current ? "Here" : end.label.split(",")[0].trim());
export const defaultName = (ends) => `${shortName(ends.from)} to ${shortName(ends.to)}`.slice(0, NAME_MAX);

function newId() {
  return crypto.randomUUID ? crypto.randomUUID() : `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

/** Save `ends` as `name`: replaces a trip with the same name, else adds it first. */
export function withTrip(list, name, ends) {
  const clean = name.trim().slice(0, NAME_MAX);
  const old = list.find((t) => sameName(t.name, clean));
  const trip = { id: old?.id || newId(), name: clean, from: ends.from, to: ends.to, used: Date.now() };
  return [trip, ...list.filter((t) => t !== old)];
}

/** Most recently used first. */
export const touched = (list, id) => {
  const t = list.find((x) => x.id === id);
  return t ? [{ ...t, used: Date.now() }, ...list.filter((x) => x !== t)] : list;
};

// "Your trips": one tap fills both boxes and plans the trip.
export function TripsRow({ trips, onUse, onRemove, busyId, disabled }) {
  const [editing, setEditing] = useState(false);
  useEffect(() => { if (!trips.length) setEditing(false); }, [trips.length]);
  if (!trips.length) return null;
  return (
    <section id="trips" aria-labelledby="trips-title" className={editing ? "editing" : undefined}>
      <div className="trips-head">
        <h3 id="trips-title" className="trips-title">Your trips</h3>
        <button
          type="button"
          id="trips-edit"
          className="trips-edit"
          aria-pressed={editing}
          onClick={() => setEditing(!editing)}
        >
          {editing ? "Done" : <><Pencil size={13} aria-hidden="true" />Edit</>}
        </button>
      </div>
      <ul className={trips.length > 2 ? "trips-list many" : "trips-list"}>
        {trips.map((t) => (
          <li key={t.id} className="trip-item">
            <button
              type="button"
              className="trip"
              aria-busy={busyId === t.id}
              aria-label={editing ? undefined : `Plan ${t.name}: ${t.from.label} to ${t.to.label}`}
              disabled={disabled || editing}
              onClick={() => onUse(t)}
            >
              <span className="trip-icon" aria-hidden="true"><Route size={15} /></span>
              <span className="trip-name">{t.name}</span>
              <span className="trip-ends">
                {shortName(t.from)}
                <span aria-hidden="true"> → </span>
                {shortName(t.to)}
              </span>
            </button>
            {editing ? (
              <button
                type="button"
                className="trip-remove"
                aria-label={`Remove ${t.name}`}
                onClick={() => onRemove(t)}
              >
                <X size={14} aria-hidden="true" />
              </button>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

// "Leave": now, or up to 30 minutes from now. The % on the plan are then for that later start.
export function LeaveWhen({ value, onChange, disabled }) {
  return (
    <div id="leave" className="leave-row">
      <Clock3 size={16} aria-hidden="true" />
      <span className="leave-label" id="leave-label">Leave</span>
      <div className="segmented leave-choices" role="radiogroup" aria-labelledby="leave-label">
        {LEAVE_CHOICES.map((m) => (
          <button
            type="button"
            key={m}
            id={`leave-${m}`}
            role="radio"
            aria-checked={value === m}
            aria-label={m ? `In ${m} minutes` : "Now"}
            className={value === m ? "chosen" : undefined}
            disabled={disabled}
            onClick={() => value !== m && onChange(m)}
          >
            {m ? `${m} min` : "Now"}
          </button>
        ))}
      </div>
    </div>
  );
}

// The bottom of the plan summary: save this trip under a name, or say which saved trip it is.
export function SaveTrip({ ends, trips, onSave }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const input = useRef(null);
  const saved = ends ? trips.find((t) => sameTrip(t, ends)) : null;

  useEffect(() => { setOpen(false); }, [ends]);
  useEffect(() => { if (open) input.current?.select(); }, [open]);

  if (!ends) return null;
  if (saved && !open) {
    return (
      <div className="trip-save">
        <span id="trip-saved" className="trip-saved">
          <BookmarkCheck size={16} aria-hidden="true" />
          Saved as <strong>{saved.name}</strong>
        </span>
      </div>
    );
  }
  const clash = name.trim() ? trips.find((t) => sameName(t.name, name)) : null;
  const full = !clash && trips.length >= TRIP_LIMIT;
  const save = () => {
    if (!name.trim() || full) return;
    onSave(name, ends);
    setOpen(false);
  };

  if (!open) {
    return (
      <div className="trip-save">
        <button
          type="button"
          id="save-trip"
          className="trip-save-open"
          onClick={() => { setName(defaultName(ends)); setOpen(true); }}
        >
          <Bookmark size={16} aria-hidden="true" />
          Save trip
        </button>
        <span className="trip-save-hint">Plan it again in one tap</span>
      </div>
    );
  }
  return (
    <form
      className="trip-save trip-save-form"
      onSubmit={(e) => { e.preventDefault(); save(); }}
      onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
    >
      <label htmlFor="trip-name" className="trip-save-label">Name this trip</label>
      <div className="trip-save-fields">
        <input
          ref={input}
          id="trip-name"
          value={name}
          maxLength={NAME_MAX}
          autoComplete="off"
          enterKeyHint="done"
          onChange={(e) => setName(e.target.value)}
        />
        <button type="submit" id="trip-name-save" className="btn btn-primary btn-sm" disabled={!name.trim() || full}>
          {clash ? "Replace" : "Save"}
        </button>
        <button type="button" className="icon-btn" aria-label="Cancel" onClick={() => setOpen(false)}>
          <X size={16} aria-hidden="true" />
        </button>
      </div>
      {clash ? <p className="trip-save-note" role="status">Replaces your trip called {clash.name}.</p> : null}
      {full ? (
        <p className="trip-save-note" role="status">
          You have {TRIP_LIMIT} saved trips. Remove one under Your trips to save another.
        </p>
      ) : null}
    </form>
  );
}
