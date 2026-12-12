const token = location.hash.slice(1) || sessionStorage.getItem('tracker-phone-token') || '';
if (location.hash) {
  sessionStorage.setItem('tracker-phone-token', token);
  history.replaceState(null, '', location.pathname);
}
const headers = { Authorization: `Bearer ${token}` };
const status = document.getElementById('status');
const fenceStatus = document.getElementById('fence');
const actionStatus = document.getElementById('action-status');
const buttons = [...document.querySelectorAll('[data-command]')];
const center = document.getElementById('center');
const map = L.map('map', { maxZoom: 20 }).setView([39, -96], 4);
const trail = L.polyline([], { color: '#298ce6', weight: 4 }).addTo(map);
const imagery = L.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}',
  { maxNativeZoom: 16, maxZoom: 20, attribution: 'USGS National Geospatial Program' });
let pin;
let fenceLayer;
let fenceKey;
let commandPending = false;
let localStatusUntil = 0;

document.getElementById('aerial').addEventListener('click', event => {
  const enabled = !map.hasLayer(imagery);
  if (enabled) imagery.addTo(map);
  else imagery.remove();
  event.currentTarget.setAttribute('aria-pressed', String(enabled));
});
center.addEventListener('click', () => { if (pin) map.setView(pin.getLatLng(), Math.max(16, map.getZoom())); });
for (const button of buttons) {
  button.addEventListener('click', async () => {
    if (commandPending) return;
    commandPending = true;
    try {
      const response = await fetch('/api/signal/' + button.dataset.command,
        { method: 'POST', headers, signal: AbortSignal.timeout(3000) });
      actionStatus.textContent = response.ok ? 'Waiting for collar confirmation' : 'Command unavailable';
    } catch {
      actionStatus.textContent = 'Could not reach the Pi';
    } finally {
      commandPending = false;
      localStatusUntil = Date.now() + 4000;
    }
  });
}

async function poll() {
  try {
    const response = await fetch('/api/status', { headers, signal: AbortSignal.timeout(3000) });
    if (response.status === 401) {
      status.textContent = 'Open the current phone link shown on the Pi.';
      return;
    }
    if (!response.ok) throw new Error('Pi unavailable');
    const state = await response.json();
    for (const button of buttons) button.disabled = !state.link;
    status.textContent = state.metrics;
    fenceStatus.textContent = state.fenceStatus;
    if (state.command || Date.now() >= localStatusUntil) actionStatus.textContent = state.command || '';
    if (state.point) {
      if (!pin) {
        pin = L.circleMarker(state.point, { radius: 9, color: '#fff', weight: 3, fillOpacity: 1 }).addTo(map);
        map.setView(state.point, 17);
        center.disabled = false;
      }
      pin.setLatLng(state.point).setStyle({ fillColor: state.fresh ? '#298ce6' : '#ab761e' });
    }
    const segments = [[]];
    for (const point of state.trail) {
      if (point) segments.at(-1).push(point);
      else segments.push([]);
    }
    trail.setLatLngs(segments);
    const fences = state.fences ?? (state.fence ? [state.fence] : []);
    const nextFence = JSON.stringify(fences);
    if (nextFence !== fenceKey) {
      fenceKey = nextFence;
      fenceLayer?.remove();
      fenceLayer = L.layerGroup(fences.map(fence => {
        const style = { color: fence.mode === 'outside' ? '#f5a778' : '#78d99e', fillOpacity: .08, interactive: false };
        return fence.shape === 'circle' ? L.circle(fence.center, { ...style, radius: fence.radiusFeet * .3048 }) :
          L.polygon(fence.points, style);
      })).addTo(map);
    }
  } catch {
    status.textContent = 'Pi unavailable · reconnecting';
    for (const button of buttons) button.disabled = true;
  }
  setTimeout(poll, 1000);
}
poll();
