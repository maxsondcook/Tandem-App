// Share my ETA, the friend's side: the page at /s/<id>. Shows where the rider is, the route they have
// left, and when they'll arrive, refreshed every few seconds. No sign-in; the link is the access.
// (docs/prd-share-eta.md; the server is app/share.py)

import { useEffect, useRef, useState } from "react";
import { Bike, Flag, Footprints, MapPinOff } from "lucide-react";
import { drawRoute, mapAvailable, mapReady, moveTracker } from "./map.js";
import { BrandMark, humanAge, Time } from "./ui.jsx";

const POLL_MS = 5000;           // while the ride is on
const POLL_ARRIVED_MS = 30000;  // after arrival: only to notice when the link ends
const timeOf = (epoch) => new Date(epoch * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

function Status({ v }) {
  const dest = v.destination?.name || "their destination";
  const [Icon, line] = v.phase === "arrived" ? [Flag, <>Arrived at <strong>{dest}</strong></>]
    : v.phase === "to_dock" ? [Footprints, <>Walking to pick up a bike at <strong>{v.start_dock?.name}</strong></>]
      : v.phase === "riding" ? [Bike, <>Biking to <strong>{v.end_dock?.name || dest}</strong></>]
        : [Footprints, <>Walking to <strong>{dest}</strong></>];
  return (
    <p className="share-phase">
      <Icon size={17} aria-hidden="true" />
      <span>{line}</span>
    </p>
  );
}

export default function ShareView({ id }) {
  const [view, setView] = useState(null);
  const [state, setState] = useState("loading");   // loading | live | ended | error
  const [offline, setOffline] = useState(false);   // the last refresh failed; showing the one before
  const [mapStatus, setMapStatus] = useState("loading");
  const mapEl = useRef(null);
  const drawn = useRef("");

  useEffect(() => {
    document.title = "Live ride · Tandem";
    const robots = document.createElement("meta");
    robots.name = "robots";
    robots.content = "noindex";
    document.head.append(robots);
  }, []);

  useEffect(() => {
    let stop = false;
    let timer;
    async function poll() {
      let next = POLL_MS;
      try {
        const res = await fetch(`/api/share/${encodeURIComponent(id)}`, { cache: "no-store" });
        if (stop) return;
        if (res.status === 404) {
          setState("ended");
          return;                                  // over: stop asking
        }
        if (!res.ok) throw new Error(String(res.status));
        const data = await res.json();
        if (stop) return;
        setView(data);
        setState("live");
        setOffline(false);
        if (data.status === "arrived") next = POLL_ARRIVED_MS;
      } catch {
        if (stop) return;
        setOffline(true);
        setState((s) => (s === "loading" ? "error" : s));
      }
      timer = setTimeout(poll, next);
    }
    poll();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [id]);

  // The map: the route is drawn again only when it changes (a reroute); the rider's dot moves every refresh.
  useEffect(() => {
    if (!view) return;
    let cancelled = false;
    (async () => {
      await mapReady();
      if (cancelled) return;
      if (!mapAvailable()) {
        setMapStatus("off");
        return;
      }
      setMapStatus("on");
      const pos = view.position ? [view.position.lat, view.position.lon] : null;
      const key = JSON.stringify([view.legs.map((l) => [l.mode, l.path.length, l.path[0]]), view.end_dock, !!view.start_dock]);
      if (key !== drawn.current) {
        const dots = [];
        if (view.start_dock) dots.push([view.start_dock, "pick", `Pick up: ${view.start_dock.name}`]);
        if (view.end_dock) dots.push([view.end_dock, "drop", `Drop off: ${view.end_dock.name}`]);
        dots.push([view.destination, "dest", view.destination.name || "Destination"]);
        await drawRoute(mapEl.current, dots, view.legs, { fit: !drawn.current, also: pos ? [pos] : [] });
        drawn.current = key;
      }
      if (pos && !cancelled) moveTracker(pos, view.position.heading ?? 0, false);
    })();
    return () => {
      cancelled = true;
    };
  }, [view]);

  const live = state === "live" && view;
  const statusWord = state === "ended" ? "Ended" : !live ? "Connecting" : offline ? "Reconnecting" : view.status === "arrived" ? "Arrived" : "Live";
  const dataState = state === "ended" ? "down" : live && !offline ? "live" : "loading";

  return (
    <div className="app has-plan share-page">
      <header className="topbar">
        <h1 className="brand">
          <BrandMark />
          Tandem
        </h1>
        <div className="topbar-actions">
          <span id="live-status" data-state={dataState}>
            <span className="live-dot" aria-hidden="true" />
            {statusWord}
            {live && !offline && view.status !== "arrived" ? (
              <span className="live-long"> · {humanAge(view.updated_seconds_ago)}</span>
            ) : null}
          </span>
        </div>
      </header>

      <main className="layout">
        <section className="panel" aria-label="Shared ride">
          {state === "ended" || (state === "error" && !view) ? (
            <div className="card share-card share-over" role="status">
              <span className="eyebrow">Live ride</span>
              <h2>{state === "ended" ? "This ride is over" : "Can't reach Tandem right now"}</h2>
              <p>
                {state === "ended"
                  ? "The rider arrived or stopped sharing, so this link no longer shows where they are."
                  : "Check your connection. This page will keep trying."}
              </p>
              <a className="btn btn-primary btn-sm" href="/">Plan your own ride</a>
            </div>
          ) : null}

          {state === "loading" ? <div className="card share-card share-loading" aria-busy="true">Loading the ride…</div> : null}

          {view && state !== "ended" ? (
            <div className="card share-card" aria-live="polite">
              <div className="share-head">
                <span className="eyebrow">{view.status === "arrived" ? "Arrived at" : "Arriving around"}</span>
                {view.simulated ? <span className="tag">Simulated ride</span> : null}
              </div>
              <div className="eta-row">
                <p className="eta">
                  <Time value={timeOf(view.arrive_at)} />
                </p>
                {view.status === "arrived" ? null : (
                  <div className="eta-total">
                    <strong>{Math.max(1, view.minutes_left)} min</strong>
                    <span>to go</span>
                  </div>
                )}
              </div>
              <Status v={view} />
              <p className="share-note">
                {view.status === "arrived"
                  ? "This link stops working soon."
                  : <>{view.destination?.name ? <>Heading to {view.destination.name}. </> : null}The link stops working when the ride ends.</>}
              </p>
            </div>
          ) : null}

          <div className="map-wrap" hidden={state === "ended" || !view}>
            <div className="map-slot" data-map={mapStatus}>
              <div id="map" ref={mapEl} />
              {mapStatus === "off" ? (
                <div className="map-off">
                  <MapPinOff size={20} aria-hidden="true" />
                  <span>Map unavailable right now. The arrival time still updates.</span>
                </div>
              ) : null}
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
