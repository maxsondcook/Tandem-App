let mapKind = null;
let map = null;
let drawn = [];
let tracker = null;
let ready = null;

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = src;
    s.onload = resolve;
    s.onerror = reject;
    document.head.append(s);
  });
}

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

export async function drawRoute(el, dots, legs, { fit = true } = {}) {
  await mapReady();
  if (!el || !mapKind) return;
  if (mapKind === "google") {
    if (!map) {
      map = new window.google.maps.Map(el, {
        mapTypeControl: false,
        streetViewControl: false,
        fullscreenControl: false,
      });
    }
    drawn.forEach((d) => d.setMap(null));
    drawn = [];
    const bounds = new window.google.maps.LatLngBounds();
    for (const leg of legs) {
      const path = leg.path.map(([lat, lng]) => ({ lat, lng }));
      path.forEach((p) => bounds.extend(p));
      drawn.push(new window.google.maps.Polyline(leg.mode === "BICYCLE"
        ? { path, map, strokeColor: "#1d4ed8", strokeWeight: 6, strokeOpacity: leg.done ? 0.35 : 1 }
        : {
            path,
            map,
            strokeOpacity: 0,
            icons: [{
              icon: {
                path: "M 0,-1 0,1",
                strokeOpacity: leg.done ? 0.35 : 1,
                strokeColor: "#555",
                scale: 3,
              },
              offset: "0",
              repeat: "12px",
            }],
          }));
    }
    for (const [p, color, title] of dots) {
      const position = { lat: p.lat, lng: p.lon };
      bounds.extend(position);
      drawn.push(new window.google.maps.Marker({
        position,
        map,
        title,
        icon: {
          path: window.google.maps.SymbolPath.CIRCLE,
          scale: 8,
          fillColor: color,
          fillOpacity: 1,
          strokeColor: "#fff",
          strokeWeight: 2,
        },
      }));
    }
    if (fit) map.fitBounds(bounds, 30);
  } else if (mapKind === "leaflet") {
    const L = window.L;
    if (!map) {
      map = L.map(el);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap contributors",
      }).addTo(map);
      drawn = L.layerGroup().addTo(map);
    }
    drawn.clearLayers();
    for (const leg of legs) {
      L.polyline(leg.path, leg.mode === "BICYCLE"
        ? { color: "#1d4ed8", weight: 6, opacity: leg.done ? 0.35 : 1 }
        : { color: "#555", weight: 4, dashArray: "4 8", opacity: leg.done ? 0.35 : 1 }).addTo(drawn);
    }
    for (const [p, color, title] of dots) {
      L.circleMarker([p.lat, p.lon], {
        radius: 8,
        color: "#fff",
        weight: 2,
        fillColor: color,
        fillOpacity: 1,
      }).bindTooltip(title).addTo(drawn);
    }
    map.invalidateSize();
    if (fit) map.fitBounds(L.featureGroup(drawn.getLayers()).getBounds(), { padding: [30, 30] });
  }
}

export function moveTracker(pos, heading, follow) {
  if (mapKind === "google") {
    const icon = {
      path: window.google.maps.SymbolPath.FORWARD_CLOSED_ARROW,
      scale: 6,
      rotation: heading,
      fillColor: "#1d4ed8",
      fillOpacity: 1,
      strokeColor: "#fff",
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
      tracker = L.circleMarker(pos, {
        radius: 9,
        color: "#fff",
        weight: 3,
        fillColor: "#1d4ed8",
        fillOpacity: 1,
      }).addTo(map);
    } else tracker.setLatLng(pos);
    if (follow) map.setView(pos, Math.max(map.getZoom(), 17), { animate: false });
  }
}

export function removeTracker() {
  if (!tracker) return;
  if (mapKind === "google") tracker.setMap(null);
  else tracker.remove();
  tracker = null;
}
