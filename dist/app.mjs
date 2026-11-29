import { parseGpsLine } from './gps.mjs';
import { fenceDistanceFeet, insideFence, trackFenceAlerts, trackFenceCrossings, validFence } from './geofence.mjs';

const ui = Object.fromEntries([...document.querySelectorAll('[id]')].map(element => [element.id, element]));
const leaflet = window.L;
const trackerWeb = document.documentElement.hasAttribute('data-tracker-web');
const directWifi = document.documentElement.hasAttribute('data-direct-wifi');
const overview = [39, -96];
const map = leaflet?.map(ui.map, { maxZoom: 19 }).setView(overview, 4);
const mapNotice = ui['map-notice'];
if (map) {
  const basemaps = {
    street: leaflet.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }),
    satellite: leaflet.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}', {
      maxZoom: 19,
      maxNativeZoom: 16,
      attribution: 'USDA, <a href="https://www.usgs.gov/programs/national-geospatial-program/national-map">USGS The National Map</a>',
    }),
  };
  const viewControl = ui['map-view'];
  const viewButtons = [...viewControl.querySelectorAll('button')];
  let activeView;

  function switchView(view) {
    if (view === activeView) return;
    basemaps[activeView]?.remove();
    activeView = view;
    ui.map.dataset.view = view;
    mapNotice.hidden = true;
    basemaps[view]?.addTo(map);
    for (const button of viewButtons) {
      button.setAttribute('aria-pressed', String(button.value === view));
    }
  }

  for (const [view, tiles] of Object.entries(basemaps)) {
    tiles.on('load', () => {
      if (view !== activeView) return;
      mapNotice.hidden = Boolean(tiles.getContainer().querySelector('.leaflet-tile-loaded'));
      mapNotice.textContent = view === 'satellite'
        ? 'Satellite imagery is unavailable here. Switch to Street to try the street map.'
        : 'Map tiles are unavailable. GPS readings still work.';
    });
  }
  for (const button of viewButtons) {
    button.addEventListener('click', () => switchView(button.value));
  }
  switchView(directWifi ? 'offline' : 'street');
  viewControl.hidden = false;
} else {
  mapNotice.textContent = 'Map library could not load. GPS readings still work.';
  mapNotice.hidden = false;
}

const demonstration = [
  [41.91358, -87.63453], [41.91416, -87.63398], [41.91475, -87.63359],
  [41.91542, -87.63355], [41.91575, -87.63304], [41.91623, -87.63276],
];
const serialSupported = 'serial' in navigator;
const lines = [];
const trail = [];
let marker;
let polyline;
let lastFixAt = null;
let fixLost = false;
let demoTimer;
let active;
let wifiOnline = false;
let setupNoticeAt = 0;
const fenceStorageKey = 'dog-tracker:geofence';
const fenceCrossings = trackFenceCrossings();
const fenceAlerts = trackFenceAlerts();
let fence = readFence();
let draftFence;
let fenceLayer;
const AudioOutput = window.AudioContext ?? window.webkitAudioContext;
const speech = window.speechSynthesis;
const supportsVibration = typeof navigator.vibrate === 'function';
let audio;
let alertsEnabled = false;

ui['voice-option'].hidden = !speech;
ui['vibration-option'].hidden = !supportsVibration;

function soundAlert(level, words) {
  if (audio?.state === 'running') {
    for (let pulse = 0; pulse < level; pulse++) {
      const start = audio.currentTime + pulse * .16;
      const tone = audio.createOscillator();
      const volume = audio.createGain();
      tone.frequency.value = level === 4 ? 940 : 560 + level * 90;
      volume.gain.setValueAtTime(.0001, start);
      volume.gain.exponentialRampToValueAtTime(.18, start + .015);
      volume.gain.exponentialRampToValueAtTime(.0001, start + .10);
      tone.connect(volume).connect(audio.destination);
      tone.start(start);
      tone.stop(start + .11);
    }
  }
  if (ui['voice-alerts'].checked && speech) {
    const voice = speech.getVoices().find(candidate => candidate.localService && /^en\b/i.test(candidate.lang));
    if (voice) {
      speech.cancel();
      const warning = new SpeechSynthesisUtterance(words);
      warning.voice = voice;
      speech.speak(warning);
    } else {
      ui['alert-status'].textContent = 'Voice needs an installed English voice. Tones are still available.';
    }
  }
  if (supportsVibration && ui['vibration-alerts'].checked) {
    navigator.vibrate(Array.from({ length: 2 * level - 1 }, (_, i) => i % 2 ? 80 : 130));
  }
}

ui['enable-alerts'].addEventListener('click', async () => {
  alertsEnabled = !alertsEnabled;
  const enabled = alertsEnabled;
  ui['enable-alerts'].setAttribute('aria-pressed', String(enabled));
  ui['enable-alerts'].textContent = enabled ? 'Mute alerts' : 'Enable alerts';
  ui['alert-status'].hidden = !enabled;
  if (!enabled) {
    speech?.cancel();
    if (supportsVibration) navigator.vibrate(0);
    return;
  }
  fenceAlerts.reset();
  ui['alert-status'].textContent = 'Keep this page visible for alerts.';
  try {
    if (AudioOutput && !audio) audio = new AudioOutput();
    if (audio && audio.state !== 'running') await audio.resume();
  } catch {
    ui['alert-status'].textContent = 'This browser could not start alert tones.';
  }
  if (alertsEnabled) soundAlert(1, 'Fence alerts enabled.');
});

function notifyFence(inside, distance, outsideConfirmed = false) {
  if (!alertsEnabled || document.hidden) return;
  const level = fenceAlerts.sample(inside, distance, outsideConfirmed);
  if (level === 4) soundAlert(level, `${Math.max(1, Math.round(distance))} feet outside the fence.`);
  else if (level) soundAlert(level, `Within ${[20, 10, 5][level - 1]} feet of the fence.`);
}

function readFence() {
  try {
    const saved = JSON.parse(localStorage.getItem(fenceStorageKey));
    return validFence(saved) ? saved : undefined;
  } catch {
    return undefined;
  }
}

function fenceStatus(message, state = '') {
  const status = ui['fence-status'];
  if (status.textContent !== message) status.textContent = message;
  status.dataset.state = state;
  const overlay = ui['fence-overlay'];
  overlay.hidden = !state;
  if (state && overlay.textContent !== message) overlay.textContent = message;
  overlay.dataset.state = state;
}

function resetFenceMonitor() {
  fenceCrossings.reset();
  fenceAlerts.reset();
  if (draftFence) return;
  if (!map) fenceStatus('The map needs to load before you can draw a geofence.');
  else if (fence) fenceStatus('Waiting for a fresh GPS position.');
  else fenceStatus('Draw a boundary on the map for on-screen alerts.');
}

function evaluateFence(point) {
  if (!fence || draftFence) return;
  const inside = insideFence(point, fence);
  const distance = fenceDistanceFeet(point, fence);
  const feet = `${distance.toFixed(distance < 20 ? 1 : 0)} ft`;
  const prefix = demoTimer ? 'Demo · ' : '';
  if (inside) {
    if (!demoTimer) fenceCrossings.sample(true, performance.now());
    const limit = [5, 10, 20].find(threshold => distance <= threshold);
    const state = { 5: 'edge', 10: 'very-near', 20: 'near' }[limit] ?? 'inside';
    const message = limit ? `Within ${limit} ft of fence · ${feet} inside` : `${feet} inside the fence`;
    fenceStatus(prefix + message, state);
    notifyFence(true, distance);
    return;
  }
  const state = demoTimer ? 'outside' : fenceCrossings.sample(false, performance.now());
  fenceStatus(`${prefix}${feet} outside the fence${state === 'checking' ? ' · checking' : ''}`, state);
  notifyFence(false, distance, state === 'outside');
}

function renderFence() {
  const drawing = Boolean(draftFence);
  ui['draw-fence'].hidden = drawing;
  ui['draw-fence'].disabled = !map;
  ui['draw-fence'].textContent = fence ? 'Redraw fence' : 'Draw fence';
  for (const key of ['save-fence', 'add-fence-fix', 'undo-corner', 'cancel-fence']) ui[key].hidden = !drawing;
  ui['save-fence'].disabled = !draftFence || draftFence.length < 3;
  ui['add-fence-fix'].disabled = !freshFenceFix();
  ui['undo-corner'].disabled = !draftFence?.length;
  for (const key of ['show-fence', 'remove-fence']) ui[key].hidden = drawing || !fence || !map;
  ui.map.dataset.drawing = drawing;
  fenceLayer?.remove();
  fenceLayer = undefined;

  const points = draftFence ?? fence;
  if (!map || !points?.length) return;
  const color = drawing ? '#265da6' : '#0a7453';
  const options = { color, fillOpacity: .12, weight: 3, interactive: false };
  fenceLayer = leaflet.layerGroup().addTo(map);
  if (points.length >= 3) leaflet.polygon(points, options).addTo(fenceLayer);
  else if (points.length === 2) leaflet.polyline(points, options).addTo(fenceLayer);
  if (drawing) {
    for (const point of points) leaflet.circleMarker(point, { ...options, radius: 4, fillOpacity: 1 }).addTo(fenceLayer);
  }
}

function finishFenceEdit() {
  draftFence = undefined;
  renderFence();
  resetFenceMonitor();
  const fresh = !fixLost && lastFixAt !== null && Date.now() - lastFixAt <= 10000;
  if ((demoTimer || ((active || wifiOnline) && fresh)) && trail.length) evaluateFence(trail.at(-1));
}

ui['draw-fence'].addEventListener('click', () => {
  draftFence = [];
  fenceCrossings.reset();
  fenceAlerts.reset();
  fenceStatus('Tap the map or add your current position. Add at least three corners in boundary order.');
  renderFence();
});
function addFenceCorner(point) {
  if (!draftFence) return;
  if (draftFence.length === 40) {
    fenceStatus('A fence can have up to 40 corners.');
    return;
  }
  draftFence.push(point);
  fenceStatus(`${draftFence.length} ${draftFence.length === 1 ? 'corner' : 'corners'}. Tap another corner or save the fence.`);
  renderFence();
}
map?.on('click', ({ latlng }) => {
  const { lat, lng } = latlng.wrap();
  addFenceCorner([lat, lng]);
});
function freshFenceFix() {
  return Boolean((demoTimer || active || wifiOnline) && !fixLost && lastFixAt !== null && Date.now() - lastFixAt <= 10000);
}
ui['add-fence-fix'].addEventListener('click', () => {
  if (freshFenceFix()) addFenceCorner(trail.at(-1));
});
ui['undo-corner'].addEventListener('click', () => {
  draftFence.pop();
  fenceStatus('Tap the map or add your current position. Add at least three corners in boundary order.');
  renderFence();
});
ui['cancel-fence'].addEventListener('click', finishFenceEdit);
ui['save-fence'].addEventListener('click', () => {
  if (!validFence(draftFence)) {
    fenceStatus('Use distinct corners around a single boundary with no crossing edges.');
    return;
  }
  try {
    localStorage.setItem(fenceStorageKey, JSON.stringify(draftFence));
  } catch {
    fenceStatus('This browser could not save the fence. Check its site storage settings.');
    return;
  }
  fence = draftFence;
  finishFenceEdit();
});
ui['show-fence'].addEventListener('click', () => map.fitBounds(fence, { padding: [24, 24], maxZoom: 19 }));
ui['remove-fence'].addEventListener('click', () => {
  try {
    localStorage.removeItem(fenceStorageKey);
  } catch {
    fenceStatus('This browser could not remove the saved fence.');
    return;
  }
  fence = undefined;
  finishFenceEdit();
});
renderFence();
resetFenceMonitor();

function showConnection(source, message) {
  ui.source.textContent = source;
  ui.source.dataset.active = source !== 'Disconnected';
  ui.connection.textContent = message;
}

function clearTrack() {
  marker?.remove();
  polyline?.remove();
  marker = polyline = undefined;
  trail.length = lines.length = 0;
  lastFixAt = null;
  fixLost = false;
  resetFenceMonitor();
  for (const key of ['latitude', 'longitude', 'satellites', 'updated']) ui[key].textContent = '—';
  ui.fix.textContent = 'Waiting for a position.';
  ui.log.textContent = 'No data received.';
  ui.center.disabled = true;
  map?.setView(overview, 4);
}

function updateFixStatus() {
  if (setupNoticeAt && Date.now() - setupNoticeAt > 25000) clearWifiSetup();
  const stale = lastFixAt !== null && Date.now() - lastFixAt > 10000;
  const old = !demoTimer && (fixLost || stale);
  const live = active || wifiOnline;
  ui['add-fence-fix'].disabled = !freshFenceFix();
  if (!demoTimer && (!live || old || lastFixAt === null)) resetFenceMonitor();
  marker?.setStyle({ fillColor: old || (!live && !demoTimer) ? '#a06a1b' : '#127550' });
  if (lastFixAt === null) {
    ui.fix.textContent = fixLost ? 'GPS is searching for satellites. Try a clear view of the sky.' : 'Waiting for a position.';
  } else if (demoTimer) {
    ui.fix.textContent = 'Simulated GPS fix';
  } else if (!live) {
    ui.fix.textContent = `Last known position · ${trackerWeb ? 'tracker unreachable' : 'USB disconnected'}`;
  } else {
    ui.fix.textContent = old ? 'Last known position · awaiting a fresh fix' : 'GPS position received';
  }
}

function showPosition(reading) {
  if (reading.satellites !== null) ui.satellites.textContent = reading.satellites;
  fixLost = !reading.hasFix;
  if (reading.hasFix) {
    const { latitude, longitude } = reading;
    const point = [latitude, longitude];
    const lastPoint = trail.at(-1);
    if (!lastPoint || lastPoint[0] !== latitude || lastPoint[1] !== longitude) {
      trail.push(point);
      if (trail.length > 300) trail.shift();
      if (map && !marker) {
        polyline = leaflet.polyline(trail, { color: '#127550', weight: 4 }).addTo(map);
        marker = leaflet.circleMarker(point, { radius: 9, color: '#fff', weight: 3, fillOpacity: 1 }).addTo(map);
        map.setView(point, 16);
        ui.center.disabled = false;
      }
      polyline?.setLatLngs(trail);
      marker?.setLatLng(point);
    }
    lastFixAt = Date.now();
    ui.latitude.textContent = latitude.toFixed(6);
    ui.longitude.textContent = longitude.toFixed(6);
    ui.updated.textContent = new Date(lastFixAt).toLocaleTimeString();
    evaluateFence(point);
  }
  updateFixStatus();
}

function clearWifiSetup() {
  setupNoticeAt = 0;
  ui['wifi-setup'].hidden = true;
  ui['setup-network'].textContent = '';
  ui['setup-password'].textContent = '';
}

function handleLine(line) {
  const text = line.trim().slice(0, 512);
  if (!text) return;
  const setup = text.match(/SETUP Wi-Fi: (DogTracker-[0-9A-F]{6}) \| Password: ([0-9A-F]{16}) \| http:\/\/192\.168\.4\.1\/$/);
  const dashboard = text.match(/^Dashboard: (http:\/\/(?:\d{1,3}\.){3}\d{1,3}\/)$/);
  if (setup) {
    setupNoticeAt = Date.now();
    ui['wifi-setup'].hidden = false;
    ui['setup-network'].textContent = setup[1];
    ui['setup-password'].textContent = setup[2];
    ui['device-status'].hidden = true;
    ui['dashboard-address'].hidden = true;
  } else if (dashboard) {
    ui['dashboard-link'].href = dashboard[1];
    ui['dashboard-link'].textContent = dashboard[1];
    ui['dashboard-address'].hidden = false;
  } else if (/^(?:Wi-Fi connected\.|OTA |SETUP (?:closed|could not start))/.test(text)) {
    if (text.startsWith('Wi-Fi connected.') || text.startsWith('SETUP ')) clearWifiSetup();
    ui['device-status'].textContent = text;
    ui['device-status'].hidden = false;
  }
  lines.push(setup ? 'Tracker Wi-Fi setup is available.' : text);
  if (lines.length > 40) lines.shift();
  ui.log.textContent = lines.join('\n');
  ui.log.scrollTop = ui.log.scrollHeight;
  const reading = parseGpsLine(text);
  if (reading) showPosition(reading);
}

function stopDemo() {
  clearInterval(demoTimer);
  demoTimer = undefined;
  ui.demo.textContent = 'Try demo';
}

ui.demo.addEventListener('click', () => {
  if (demoTimer) {
    stopDemo();
    clearTrack();
    showConnection('Disconnected', 'Plug in the tracker with a USB data cable or try the demo.');
    return;
  }
  clearTrack();
  showConnection('Demo', 'Showing a sample walk.');
  ui.demo.textContent = 'Stop demo';
  let step = 0;
  function advance() {
    const [latitude, longitude] = demonstration[step];
    showPosition({ hasFix: true, latitude, longitude, satellites: 9 });
    if (step === demonstration.length - 1) {
      clearInterval(demoTimer);
      ui.connection.textContent = 'Sample walk complete. Stop the demo to clear it.';
    } else {
      step += 1;
    }
  }
  demoTimer = setInterval(advance, 1700);
  advance();
});

ui.center.addEventListener('click', () => {
  if (marker) map.setView(marker.getLatLng(), Math.max(map.getZoom(), 16));
});

ui.connect.addEventListener('click', async () => {
  if (active) {
    active.stopping = true;
    ui.connect.disabled = true;
    await active.reader.cancel().catch(() => {});
    return;
  }
  stopDemo();
  clearTrack();
  ui.connect.disabled = ui.demo.disabled = true;
  let port;
  let reader;
  let opened = false;
  let message = 'USB disconnected. Connect again to resume.';
  try {
    port = await navigator.serial.requestPort();
    await port.open({ baudRate: 115200 });
    opened = true;
    await port.setSignals({ dataTerminalReady: true });
    reader = port.readable.getReader();
    active = { reader, stopping: false };
    ui.connect.textContent = 'Disconnect USB';
    ui.connect.disabled = false;
    showConnection('USB connected', 'Listening to the tracker at 115200 baud.');
    const decoder = new TextDecoder();
    let pending = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const complete = (pending + decoder.decode(value, { stream: true })).split('\n');
      pending = complete.pop().slice(-1024);
      for (const line of complete) handleLine(line);
    }
  } catch (error) {
    if (!active?.stopping) {
      if (error.name === 'NotFoundError') message = 'No serial port selected. Connect USB to try again.';
      else if (opened) message = 'USB connection ended. Check the cable and reconnect.';
      else message = `Could not open the port. Close other serial tools and try again. (${error.message})`;
    }
  } finally {
    reader?.releaseLock();
    if (opened) await port.close().catch(() => {});
    active = undefined;
    clearWifiSetup();
    ui['device-status'].hidden = true;
    ui['dashboard-address'].hidden = true;
    ui.connect.textContent = 'Connect USB';
    ui.connect.disabled = ui.demo.disabled = false;
    showConnection('Disconnected', message);
    updateFixStatus();
  }
});

async function pollTracker() {
  try {
    const response = await fetch('/api/status', { cache: 'no-store', signal: AbortSignal.timeout(3500) });
    if (!response.ok) throw new Error(`Tracker status ${response.status}`);
    const { gga, utc, chipC, version } = await response.json();
    const reading = parseGpsLine(gga);
    wifiOnline = true;
    showConnection('Wi-Fi connected', directWifi ? 'Connected to the tracker’s own Wi-Fi.' : 'Receiving updates directly from the tracker.');
    ui['tracker-time'].textContent = utc >= 0 ? new Date(utc * 1000).toISOString().slice(11, 19) : '—';
    ui['chip-temperature'].textContent = Number.isFinite(chipC) ? `${chipC.toFixed(1)} °C` : '—';
    ui['firmware-version'].textContent = `v${version}`;
    if (reading) showPosition(reading);
    else {
      ui.satellites.textContent = '—';
      showPosition({ hasFix: false, satellites: null });
    }
  } catch {
    wifiOnline = false;
    showConnection('Disconnected', 'Tracker unreachable. Reconnecting…');
    for (const key of ['satellites', 'tracker-time', 'chip-temperature']) ui[key].textContent = '—';
    updateFixStatus();
  } finally {
    setTimeout(pollTracker, 1500);
  }
}

if (trackerWeb) {
  showConnection('Connecting…', 'Waiting for the tracker to respond.');
  pollTracker();
} else if (!serialSupported) {
  ui.connect.disabled = true;
  showConnection('Disconnected', 'Open this page in desktop Chrome or Edge to connect over USB.');
}
setInterval(updateFixStatus, 1000);
