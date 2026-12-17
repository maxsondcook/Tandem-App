// Share my ETA, the rider's side (docs/prd-share-eta.md): make a private link, send where the rider is
// every few seconds, and stop. The server (app/share.py) keeps it in memory only and ends the link when
// the rider arrives, taps Stop, goes quiet for 20 minutes, or after 3 hours.

const STORE = "tandem-share";   // sessionStorage: a reload mid-ride keeps sharing; a new tab doesn't

export function loadShare() {
  try {
    const s = JSON.parse(sessionStorage.getItem(STORE) || "null");
    return s && typeof s.id === "string" && typeof s.key === "string" ? s : null;
  } catch {
    return null;
  }
}

function keep(share) {
  try {
    if (share) sessionStorage.setItem(STORE, JSON.stringify(share));
    else sessionStorage.removeItem(STORE);
  } catch { /* private mode: sharing still works until a reload */ }
}

export const shareUrl = (share) => `${window.location.origin}${share.path}`;

// The route as the server wants it: [{mode, path: [[lat, lon], ...], seconds}].
export function shareLegs(legs) {
  return (legs || []).map((l) => ({
    mode: l.mode,
    path: l.pts || l.path,
    seconds: l.seconds ?? Math.max((l.minutes || 0) * 60, 30),
  }));
}

const place = (p, name) => (p ? { lat: p.lat, lon: p.lon, name: name ?? p.name ?? p.label ?? null } : null);

// After a reroute: the whole new route once, where on it the rider is, and the docks.
export const routeUpdate = ({ legs, leg, startDock, endDock }) => ({
  legs: shareLegs(legs),
  leg: leg || 0,
  start_dock: place(startDock),
  end_dock: place(endDock),
});

export async function createShare({ legs, leg, destination, startDock, endDock, arriveAt, simulated, position }) {
  const res = await fetch("/api/share", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      legs: shareLegs(legs),
      leg: leg || 0,
      destination: place(destination, destination?.label || null),
      start_dock: place(startDock),
      end_dock: place(endDock),
      arrive_at: Math.round(arriveAt),
      simulated: !!simulated,
      position: position ? { lat: position[0], lon: position[1] } : undefined,
    }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Couldn't make a link right now.");
  const share = { id: data.id, key: data.key, path: data.path };
  keep(share);
  return share;
}

// One position. Resolves "ok", "arrived" (the server saw the rider arrive: the friend sees that for a
// while, and the rider's page can stop sending), "ended" (the link is over) or "failed" (try again later).
export async function sendPosition(share, update) {
  try {
    const res = await fetch(`/api/share/${encodeURIComponent(share.id)}/position`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: share.key, ...update }),
      keepalive: !update.legs,   // keepalive bodies are capped at 64 KB; a whole route can be bigger
    });
    if (res.status === 410 || res.status === 403) {
      keep(null);
      return "ended";
    }
    if (!res.ok) return "failed";
    const data = await res.json().catch(() => ({}));
    if (data.arrived) keep(null);
    return data.arrived ? "arrived" : "ok";
  } catch {
    return "failed";
  }
}

export async function endShare(share) {
  keep(null);
  if (!share) return;
  try {
    await fetch(`/api/share/${encodeURIComponent(share.id)}/end`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: share.key }),
      keepalive: true,
    });
  } catch { /* the link ends on its own when the phone goes quiet */ }
}

// Hand the link over: the phone's share sheet when there is one, else the clipboard.
// Resolves "shared", "copied", "cancelled" or "failed".
export async function offerLink(url, text) {
  if (navigator.share) {
    try {
      await navigator.share({ title: "Follow my ride on Tandem", text, url });
      return "shared";
    } catch (err) {
      if (err?.name === "AbortError") return "cancelled";
    }
  }
  try {
    await navigator.clipboard.writeText(`${text} ${url}`);
    return "copied";
  } catch {
    return "failed";
  }
}
