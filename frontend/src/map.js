let mapKind = null;
let map = null;
let drawn = [];
let tracker = null;
let ready = null;

const dark = () => window.matchMedia?.("(prefers-color-scheme: dark)").matches;
const pink = () => document.documentElement.dataset.theme === "pink";   // pink mode (theme.js)
let lastDraw = null;   // the last drawRoute call, so a theme change can repaint it

// Colors come from the page's CSS tokens, so the map follows light and dark mode.
function token(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}
const COLORS = () => ({
  start: token("--map-start", "#111316"),
  pick: token("--map-pick", "#0b7a4b"),
  drop: token("--map-drop", "#2b45e0"),
  dest: token("--map-dest", "#c0301f"),
  bike: token("--map-bike", "#2b45e0"),
  walk: token("--map-walk", "#4d525a"),
  casing: token("--map-casing", "#ffffff"),
  ring: token("--map-ring", "#ffffff"),
});

const GLYPH = {
  pick: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="5.5" cy="17.5" r="3.5"/><circle cx="18.5" cy="17.5" r="3.5"/><path d="M15 6a1 1 0 1 0 0-2 1 1 0 0 0 0 2zm-3 11.5V14l-3-3 4-3 2 3h2"/></svg>',
  drop: "P",
  dest: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><path d="M4 22v-7"/></svg>',
  start: "",
};
const ARROW = '<svg class="trk-arrow" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2 19 21 12 17 5 21z"/></svg>';

// Google Maps gets the same pins as Leaflet: an SVG drawn with the page's colors (not stock symbols).
function googlePin(kind, c) {
  const g = window.google.maps;
  const s = kind === "start" ? 18 : 30;
  const glyph = (inner) => `<g transform="translate(7.5 7.5) scale(0.625)" fill="none" stroke="${c.ring}" stroke-width="2.6"
    stroke-linecap="round" stroke-linejoin="round">${inner}</g>`;
  let body;
  if (kind === "start") {
    body = `<circle cx="9" cy="9" r="6.25" fill="${c.ring}" stroke="${c.start}" stroke-width="4.5"/>`;
  } else if (kind === "drop") {
    body = `<rect x="1.25" y="1.25" width="27.5" height="27.5" rx="9" fill="${c.drop}" stroke="${c.ring}" stroke-width="2.5"/>
      <text x="15" y="19.6" text-anchor="middle" font-family="Arial, sans-serif" font-size="13" font-weight="700"
      fill="${c.ring}">P</text>`;
  } else {
    const inner = kind === "pick"
      ? '<circle cx="5.5" cy="17.5" r="3.5"/><circle cx="18.5" cy="17.5" r="3.5"/><path d="M15 6a1 1 0 1 0 0-2 1 1 0 0 0 0 2zm-3 11.5V14l-3-3 4-3 2 3h2"/>'
      : '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><path d="M4 22v-7"/>';
    body = `<circle cx="15" cy="15" r="13.75" fill="${c[kind] || c.drop}" stroke="${c.ring}" stroke-width="2.5"/>${glyph(inner)}`;
  }
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${s}" height="${s}" viewBox="0 0 ${s} ${s}">${body}</svg>`;
  return {
    url: `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`,
    scaledSize: new g.Size(s, s),
    anchor: new g.Point(s / 2, s / 2),
  };
}

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = src;
    s.onload = resolve;
    s.onerror = reject;
    document.head.append(s);
  });
}

export const mapAvailable = () => mapKind !== null;

export function mapReady() {
  if (!ready) {
    ready = (async () => {
      const { maps_browser_key: key } = await (await fetch("/api/config")).json();
      if (key) {
        await new Promise((resolve, reject) => {
          window.__gmapsReady = resolve;
          const s = document.createElement("script");
          s.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(key)}&v=weekly&loading=async&callback=__gmapsReady`;
          s.onerror = reject;
          document.head.append(s);
        });
        mapKind = "google";
      } else {
        const css = document.createElement("link");
        css.rel = "stylesheet";
        css.href = "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css";
        document.head.append(css);
        await loadScript("https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js");
        mapKind = "leaflet";
      }
    })().catch(() => {
      mapKind = null;
    });
  }
  return ready;
}

// A quiet basemap so the route is the loudest thing on it.
const GOOGLE_LIGHT = [
  { elementType: "geometry", stylers: [{ color: "#f2f2f2" }] },
  { elementType: "labels.icon", stylers: [{ visibility: "off" }] },
  { elementType: "labels.text.fill", stylers: [{ color: "#5c5c5c" }] },
  { elementType: "labels.text.stroke", stylers: [{ color: "#f2f2f2" }] },
  { featureType: "poi", stylers: [{ visibility: "off" }] },
  { featureType: "poi.park", elementType: "geometry", stylers: [{ visibility: "on" }, { color: "#e3e3e3" }] },
  { featureType: "road", elementType: "geometry", stylers: [{ color: "#ffffff" }] },
  { featureType: "road.highway", elementType: "geometry", stylers: [{ color: "#dedede" }] },
  { featureType: "transit", stylers: [{ visibility: "off" }] },
  { featureType: "water", elementType: "geometry", stylers: [{ color: "#d6d6d6" }] },
];
const GOOGLE_DARK = [
  { elementType: "geometry", stylers: [{ color: "#161616" }] },
  { elementType: "labels.icon", stylers: [{ visibility: "off" }] },
  { elementType: "labels.text.fill", stylers: [{ color: "#9a9a9a" }] },
  { elementType: "labels.text.stroke", stylers: [{ color: "#161616" }] },
  { featureType: "poi", stylers: [{ visibility: "off" }] },
  { featureType: "poi.park", elementType: "geometry", stylers: [{ visibility: "on" }, { color: "#1e1e1e" }] },
  { featureType: "road", elementType: "geometry", stylers: [{ color: "#262626" }] },
  { featureType: "road.highway", elementType: "geometry", stylers: [{ color: "#303030" }] },
  { featureType: "transit", stylers: [{ visibility: "off" }] },
  { featureType: "water", elementType: "geometry", stylers: [{ color: "#0c0c0c" }] },
];

// Pink mode: blush land, white streets, rose water, plum labels.
const GOOGLE_PINK = [
  { elementType: "geometry", stylers: [{ color: "#fcebf0" }] },
  { elementType: "labels.icon", stylers: [{ visibility: "off" }] },
  { elementType: "labels.text.fill", stylers: [{ color: "#8a4a68" }] },
  { elementType: "labels.text.stroke", stylers: [{ color: "#fcebf0" }] },
  { featureType: "poi", stylers: [{ visibility: "off" }] },
  { featureType: "poi.park", elementType: "geometry", stylers: [{ visibility: "on" }, { color: "#f6dbe4" }] },
  { featureType: "road", elementType: "geometry", stylers: [{ color: "#ffffff" }] },
  { featureType: "road.highway", elementType: "geometry", stylers: [{ color: "#f8d3df" }] },
  { featureType: "transit", stylers: [{ visibility: "off" }] },
  { featureType: "water", elementType: "geometry", stylers: [{ color: "#f4c2d3" }] },
];
const googleStyle = () => (pink() ? GOOGLE_PINK : dark() ? GOOGLE_DARK : GOOGLE_LIGHT);
const googleBackground = () => (pink() ? "#fcebf0" : dark() ? "#161616" : "#f2f2f2");

// The theme changed (pink mode): restyle the basemap and repaint the route and pins in the new colors.
export function refreshMapTheme() {
  if (!map) return;
  if (mapKind === "google") map.setOptions({ styles: googleStyle(), backgroundColor: googleBackground() });
  if (lastDraw) drawRoute(lastDraw.el, lastDraw.dots, lastDraw.legs, { fit: false });
  if (tracker && mapKind === "google") tracker.setIcon({ ...tracker.getIcon(), fillColor: COLORS().bike, strokeColor: COLORS().ring });
}

// The map element can be replaced (the plan view unmounts on an error); start over on the new one.
function forgetIfMoved(el) {
  if (!map) return;
  const container = mapKind === "google" ? map.getDiv() : map.getContainer();
  if (container === el) return;
  if (mapKind === "leaflet") map.remove();
  map = null;
  drawn = [];
  tracker = null;
}

// also: more [lat, lon] points the first fit should include (the shared-ride page fits the rider in too).
export async function drawRoute(el, dots, legs, { fit = true, also = [] } = {}) {
  await mapReady();
  if (!el || !mapKind) return;
  forgetIfMoved(el);
  lastDraw = { el, dots, legs };
  const c = COLORS();
  if (mapKind === "google") {
    const g = window.google.maps;
    if (!map) {
      map = new g.Map(el, {
        mapTypeControl: false,
        streetViewControl: false,
        fullscreenControl: false,
        clickableIcons: false,
        styles: googleStyle(),
        backgroundColor: googleBackground(),
      });
    }
    drawn.forEach((d) => d.setMap(null));
    drawn = [];
    const bounds = new g.LatLngBounds();
    for (const leg of legs) {
      const path = leg.path.map(([lat, lng]) => ({ lat, lng }));
      path.forEach((p) => bounds.extend(p));
      const opacity = leg.done ? 0.35 : 1;
      if (leg.mode === "BICYCLE") {
        drawn.push(new g.Polyline({ path, map, strokeColor: c.casing, strokeWeight: 10, strokeOpacity: opacity * 0.9, zIndex: 1 }));
        drawn.push(new g.Polyline({ path, map, strokeColor: c.bike, strokeWeight: 6, strokeOpacity: opacity, zIndex: 2 }));
      } else {
        drawn.push(new g.Polyline({
          path,
          map,
          strokeOpacity: 0,
          zIndex: 2,
          icons: [{
            icon: { path: g.SymbolPath.CIRCLE, fillColor: c.walk, fillOpacity: opacity, strokeOpacity: 0, scale: 2.4 },
            offset: "0",
            repeat: "11px",
          }],
        }));
      }
    }
    for (const [p, kind, title] of dots) {
      const position = { lat: p.lat, lng: p.lon };
      bounds.extend(position);
      drawn.push(new g.Marker({ position, map, title, zIndex: 10, icon: googlePin(kind, c) }));
    }
    for (const [lat, lng] of also) bounds.extend({ lat, lng });
    if (fit) map.fitBounds(bounds, 48);
  } else if (mapKind === "leaflet") {
    const L = window.L;
    if (!map) {
      // On a phone the map sits inside a scrolling page: one finger scrolls the page, two fingers zoom the map.
      const inline = window.matchMedia?.("(max-width: 959px)").matches;
      map = L.map(el, {
        zoomControl: false,
        attributionControl: true,
        scrollWheelZoom: !inline,
        dragging: !(inline && L.Browser.mobile),
        tap: false,
      });
      L.control.zoom({ position: "topright" }).addTo(map);
      // OpenStreetMap tiles, toned down in CSS (.leaflet-tile-pane) so they match the page in light and dark.
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap contributors",
      }).addTo(map);
      drawn = L.layerGroup().addTo(map);
    }
    drawn.clearLayers();
    for (const leg of legs) {
      const opacity = leg.done ? 0.35 : 1;
      if (leg.mode === "BICYCLE") {
        L.polyline(leg.path, { color: c.casing, weight: 11, opacity: opacity * 0.9, lineCap: "round", lineJoin: "round" }).addTo(drawn);
        L.polyline(leg.path, { color: c.bike, weight: 6, opacity, lineCap: "round", lineJoin: "round" }).addTo(drawn);
      } else {
        L.polyline(leg.path, { color: c.walk, weight: 5, opacity, dashArray: "0.1 10", lineCap: "round" }).addTo(drawn);
      }
    }
    for (const [p, kind, title] of dots) {
      const size = kind === "start" ? 18 : 30;
      L.marker([p.lat, p.lon], {
        icon: L.divIcon({
          className: "",
          html: `<div class="pin pin-${kind}">${GLYPH[kind] || ""}</div>`,
          iconSize: [size, size],
          iconAnchor: [size / 2, size / 2],
        }),
        keyboard: false,
        zIndexOffset: kind === "start" ? 0 : 100,
      }).bindTooltip(title, { className: "tt", direction: "top", offset: [0, -size / 2 - 2] }).addTo(drawn);
    }
    map.invalidateSize();
    if (fit) {
      const bounds = L.featureGroup(drawn.getLayers()).getBounds();
      for (const p of also) bounds.extend(p);
      map.fitBounds(bounds, { padding: [48, 48] });
    }
  }
}

export function moveTracker(pos, heading, follow) {
  if (!map) return;
  if (mapKind === "google") {
    const icon = {
      path: window.google.maps.SymbolPath.FORWARD_CLOSED_ARROW,
      scale: 6,
      rotation: heading,
      fillColor: COLORS().bike,
      fillOpacity: 1,
      strokeColor: COLORS().ring,
      strokeWeight: 2,
    };
    const position = { lat: pos[0], lng: pos[1] };
    if (!tracker) tracker = new window.google.maps.Marker({ map, position, icon, zIndex: 999 });
    else {
      tracker.setPosition(position);
      tracker.setIcon(icon);
    }
    if (follow) {
      if (map.getZoom() < 16) map.setZoom(17);
      map.panTo(position);
    }
  } else if (mapKind === "leaflet") {
    const L = window.L;
    if (!tracker) {
      tracker = L.marker(pos, {
        icon: L.divIcon({
          className: "",
          html: `<div class="trk"><span class="trk-pulse"></span><span class="trk-dot">${ARROW}</span></div>`,
          iconSize: [40, 40],
          iconAnchor: [20, 20],
        }),
        keyboard: false,
        zIndexOffset: 1000,
      }).addTo(map);
    } else tracker.setLatLng(pos);
    const arrow = tracker.getElement()?.querySelector(".trk-arrow");
    if (arrow) arrow.style.transform = `rotate(${Math.round(heading)}deg)`;
    if (follow) map.setView(pos, Math.max(map.getZoom(), 17), { animate: false });
  }
}

export function removeTracker() {
  if (!tracker) return;
  if (mapKind === "google") tracker.setMap(null);
  else tracker.remove();
  tracker = null;
}
