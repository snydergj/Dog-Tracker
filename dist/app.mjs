import { parseGpsLine, trackGpsQuality, trackTrailMovement } from './gps.mjs';
import { circleBoundaryFeet, fenceDistanceFeet, fenceMarginFeet, insideFence, trackFenceAlerts, trackFenceCrossings, validCircle, validFence } from './geofence.mjs';

const ui = Object.fromEntries([...document.querySelectorAll('[id]')].map(element => [element.id, element]));
const leaflet = window.L;
const trackerWeb = document.documentElement.hasAttribute('data-tracker-web');
const loraBase = document.documentElement.hasAttribute('data-lora-base');
const sharedFences = trackerWeb && !loraBase;
const directWifi = document.documentElement.hasAttribute('data-direct-wifi');
const overview = [39, -96];
const map = leaflet?.map(ui.map, { maxZoom: 22 }).setView(overview, 4);
const mapNotice = ui['map-notice'];
if (document.documentElement.hasAttribute('data-pi-display')) {
  const details = ui['tracker-details'];
  const toggle = ui['pi-details'];
  ui.center.textContent = 'Center map';
  ui['pi-controls'].prepend(ui.center);
  ui['pi-controls'].hidden = false;
  details.hidden = true;

  function setDetails(open) {
    details.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    toggle.textContent = open ? 'Close details' : 'Details';
  }

  toggle.addEventListener('click', () => setDetails(details.hidden));
  details.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      setDetails(false);
      toggle.focus();
    }
  });
}
let uncertaintyRings;
if (map) {
  map.createPane('gps-uncertainty').style.zIndex = '350';
  uncertaintyRings = leaflet.layerGroup();
  const basemaps = {
    street: leaflet.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 22,
      maxNativeZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }),
    satellite: leaflet.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}', {
      maxZoom: 22,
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
const movement = trackTrailMovement();
let latestPoint;
let latestSample;
let latestErrorM;
let marker;
let polyline;
let lastFixAt = null;
let fixLost = false;
let qualityMessage = '';
let fenceTrust = false;
let demoTimer;
let active;
let wifiOnline = false;
let setupNoticeAt = 0;
const fenceStorageKey = 'dog-tracker:geofence';
const fenceCrossings = trackFenceCrossings();
const fenceAlerts = trackFenceAlerts();
const usbGps = trackGpsQuality();
let lastGgaAt = 0;
let usbError;
let pendingUsbFix;
let usbFixTimer;
const presetStorageKey = 'dog-tracker:fence-presets';
const emptyPresets = { revision: 0, active: -1, presets: [] };
const legacyFence = readFence();
let fenceBook = sharedFences ? emptyPresets : readFenceBook();
let fence = fenceBook.presets[fenceBook.active];
let draftFence;
let draftIndex = -1;
let draftRevision = 0;
let fenceLayer;
let savingFences = false;
let loadedFences = !sharedFences;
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

function notifyFence(inside, distance, outsideConfirmed = false, keepOut = false) {
  if (!alertsEnabled || document.hidden) return;
  const level = fenceAlerts.sample(inside, distance, outsideConfirmed);
  if (level === 4) soundAlert(level, `${Math.max(1, Math.round(distance))} feet ${keepOut ? 'inside the keep-out area' : 'outside the fence'}.`);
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

function validFenceBook(book) {
  return book && Number.isInteger(book.revision) && book.revision >= 0 && Number.isInteger(book.active) &&
    (book.collarBeeps === undefined || typeof book.collarBeeps === 'boolean') &&
    Array.isArray(book.presets) && book.presets.length <= 6 && book.active >= -1 && book.active < book.presets.length &&
    book.presets.every(preset => preset && typeof preset.name === 'string' && preset.name.trim() && preset.name.length <= 30 &&
      ['inside', 'outside'].includes(preset.mode) && (preset.shape === 'circle' ? validCircle(preset.center, preset.radiusFeet) :
        (preset.shape === undefined || preset.shape === 'polygon') && validFence(preset.points)));
}

function readFenceBook() {
  try {
    const saved = JSON.parse(localStorage.getItem(presetStorageKey));
    if (validFenceBook(saved)) return saved;
  } catch {}
  return legacyFence ? { revision: 0, active: 0, presets: [{ name: 'Original fence', mode: 'inside', points: legacyFence }] } : emptyPresets;
}

function fenceSaveStatus(message) {
  const status = ui['fence-save-status'];
  status.textContent = message;
  status.hidden = !message;
}

function applyFenceBook(next) {
  fenceBook = next;
  fence = next.presets[next.active];
  renderFence();
  resetFenceMonitor();
  if (freshFenceFix() && !sharedFences) evaluateFence(latestPoint, undefined, latestSample);
}

async function saveFenceBook(next) {
  if (savingFences || !loadedFences) return false;
  savingFences = true;
  renderFence();
  try {
    if (!validFenceBook(next)) return false;
    const roundPoint = point => point.map(value => Number(value.toFixed(7)));
    next = { ...next, presets: next.presets.map(preset => preset.shape === 'circle' ?
      { name: preset.name, mode: preset.mode, shape: 'circle', center: roundPoint(preset.center), radiusFeet: preset.radiusFeet } :
      { name: preset.name, mode: preset.mode, points: preset.points.map(roundPoint) }) };
    if (!validFenceBook(next)) {
      fenceSaveStatus('The boundary needs distinct corners with no crossing edges.');
      return false;
    }
    if (sharedFences) {
      const response = await fetch('/api/fences', {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Tracker-Fence': '1' },
        body: JSON.stringify(next), signal: AbortSignal.timeout(5000),
      });
      if (response.status === 409) {
        const current = await response.json();
        if (validFenceBook(current)) applyFenceBook(current);
        fenceSaveStatus('Another device changed the presets. Review them before saving again.');
        return false;
      }
      if (!response.ok) throw new Error('Fence storage unavailable');
      next = await response.json();
      if (!validFenceBook(next)) throw new Error('Invalid saved presets');
    } else {
      next = { ...next, revision: next.revision + 1 };
      localStorage.setItem(presetStorageKey, JSON.stringify(next));
    }
    applyFenceBook(next);
    fenceSaveStatus(sharedFences ? 'Saved on the tracker.' : 'Saved in this browser.');
    return true;
  } catch {
    fenceSaveStatus(sharedFences ? 'Could not save to the tracker. Check Wi-Fi and try again.' : 'This browser could not save the presets.');
    return false;
  } finally {
    savingFences = false;
    renderFence();
  }
}

async function refreshFences(revision) {
  if (savingFences || !Number.isInteger(revision) || (loadedFences && revision === fenceBook.revision)) return;
  const response = await fetch('/api/fences', { cache: 'no-store', signal: AbortSignal.timeout(3500) });
  if (!response.ok) throw new Error('Could not read presets');
  const next = await response.json();
  if (!validFenceBook(next) || savingFences || next.revision < fenceBook.revision) return;
  loadedFences = true;
  applyFenceBook(next);
  if (next.revision === 0 && legacyFence) {
    await saveFenceBook({ ...next, active: 0, presets: [{ name: 'Original fence', mode: 'inside', points: legacyFence }] });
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
  else if (fence) fenceStatus('Waiting for a reliable GPS position.');
  else fenceStatus('Draw a boundary on the map for on-screen alerts.');
}

function evaluateFence(point, outsideConfirmed, sampleId) {
  if (!fence || draftFence) return;
  const circle = fence.shape === 'circle';
  const boundary = circle ? circleBoundaryFeet(point, fence.center, fence.radiusFeet) : null;
  const inside = circle ? boundary <= 0 : insideFence(point, fence.points);
  const distance = circle ? Math.abs(boundary) : fenceDistanceFeet(point, fence.points);
  const keepOut = fence.mode === 'outside';
  const allowed = distance < .01 || (keepOut ? !inside : inside);
  const feet = `${distance.toFixed(distance < 20 ? 1 : 0)} ft`;
  const prefix = demoTimer ? 'Demo · ' : '';
  const margin = demoTimer ? 0 : fenceMarginFeet(latestErrorM);
  const position = allowed ? (keepOut ? `${feet} clear of keep-out area` : `${feet} inside the fence`) :
    (keepOut ? `${feet} inside keep-out area` : `${feet} outside the fence`);
  if (margin && distance <= margin) {
    fenceCrossings.reset();
    const reason = latestErrorM > 0 ? 'GPS uncertainty overlaps the boundary' : 'GPS estimate unavailable · within the 20 ft margin';
    fenceStatus(`${position} · ${reason}`, 'checking');
    return;
  }
  if (allowed) {
    if (!demoTimer) fenceCrossings.sample(true, performance.now());
    const clearance = distance - margin;
    const limit = [5, 10, 20].find(threshold => clearance <= threshold);
    const state = { 5: 'edge', 10: 'very-near', 20: 'near' }[limit] ?? 'inside';
    const message = limit ? `${position} · within ${limit} ft ${demoTimer ? 'of the boundary' : 'after GPS margin'}` : position;
    fenceStatus(prefix + message, state);
    notifyFence(true, clearance);
    return;
  }
  const state = demoTimer ? 'outside' : typeof outsideConfirmed === 'boolean' ? (outsideConfirmed ? 'outside' : 'checking') :
    fenceCrossings.sample(false, performance.now(), sampleId);
  fenceStatus(`${prefix}${position}${state === 'checking' ? ' · checking' : ''}`, state);
  notifyFence(false, distance, state === 'outside', keepOut);
}

function renderFence() {
  const drawing = Boolean(draftFence);
  const circle = drawing ? ui['fence-shape'].value === 'circle' : fence?.shape === 'circle';
  const center = drawing ? draftFence[0] : fence?.center;
  const radius = drawing ? ui['fence-radius'].valueAsNumber : fence?.radiusFeet;
  ui['draw-fence'].hidden = drawing;
  ui['draw-fence'].disabled = !map || !loadedFences || savingFences || (!fence && fenceBook.presets.length >= 6);
  ui['draw-fence'].textContent = fence ? 'Redraw fence' : 'Draw fence';
  ui['new-fence'].hidden = drawing || !fence;
  ui['new-fence'].disabled = !map || savingFences || fenceBook.presets.length >= 6;
  ui['preset-field'].hidden = drawing || !fenceBook.presets.length;
  const pick = ui['fence-preset'];
  pick.replaceChildren(new Option('Off', '-1'), ...fenceBook.presets.map(({ name, mode }, index) =>
    new Option(`${name} · ${mode === 'inside' ? 'stay inside' : 'keep out'}`, String(index))));
  pick.value = String(fenceBook.active);
  pick.disabled = savingFences;
  ui['fence-fields'].hidden = !drawing;
  ui['radius-field'].hidden = !drawing || !circle;
  for (const key of ['save-fence', 'add-fence-fix', 'undo-corner', 'cancel-fence']) ui[key].hidden = !drawing;
  ui['save-fence'].disabled = savingFences || !drawing || (circle ? !validCircle(center, radius) : draftFence.length < 3);
  ui['add-fence-fix'].textContent = circle ? 'Use current position as center' : 'Add current position';
  ui['undo-corner'].textContent = circle ? 'Clear center' : 'Undo corner';
  ui['add-fence-fix'].disabled = !freshFenceFix();
  ui['undo-corner'].disabled = savingFences || !draftFence?.length;
  ui['cancel-fence'].disabled = savingFences;
  ui['remove-fence'].disabled = savingFences;
  ui['import-fences'].disabled = !loadedFences || savingFences || drawing;
  const collarBeeps = ui['collar-fence-beeps'];
  collarBeeps.hidden = !sharedFences || drawing;
  collarBeeps.disabled = !loadedFences || savingFences || (!fence && !fenceBook.collarBeeps);
  collarBeeps.setAttribute('aria-pressed', String(fenceBook.collarBeeps === true));
  collarBeeps.textContent = fenceBook.collarBeeps ? 'Collar beeps on' : 'Collar beeps off';
  for (const key of ['show-fence', 'remove-fence']) ui[key].hidden = drawing || !fence || !map;
  ui.map.dataset.drawing = drawing;
  fenceLayer?.remove();
  fenceLayer = undefined;

  const points = circle ? (center ? [center] : []) : (draftFence ?? fence?.points);
  if (!map || !points?.length) return;
  const color = drawing ? '#a3e6a0' : '#8fda8c';
  const options = { color, fillOpacity: .12, weight: 3, interactive: false };
  fenceLayer = leaflet.featureGroup().addTo(map);
  if (circle && validCircle(center, radius)) leaflet.circle(center, { ...options, radius: radius * .3048 }).addTo(fenceLayer);
  else if (points.length >= 3) leaflet.polygon(points, options).addTo(fenceLayer);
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
  if (!trackerWeb && (demoTimer || (active && fresh)) && latestPoint && fenceTrust) evaluateFence(latestPoint);
}

function startFence(index) {
  draftIndex = index;
  draftRevision = fenceBook.revision;
  const preset = fenceBook.presets[index];
  draftFence = preset?.shape === 'circle' ? [preset.center] : [];
  ui['fence-name'].value = preset?.name ?? (fenceBook.presets.length ? '' : 'Property boundary');
  ui['fence-mode'].value = preset?.mode ?? 'inside';
  ui['fence-shape'].value = preset?.shape ?? 'polygon';
  ui['fence-radius'].value = preset?.radiusFeet ?? 100;
  fenceSaveStatus('');
  fenceCrossings.reset();
  fenceAlerts.reset();
  fenceDrawingHint();
  renderFence();
}
ui['draw-fence'].addEventListener('click', () => startFence(fenceBook.active));
ui['new-fence'].addEventListener('click', () => startFence(-1));
function fenceDrawingHint() {
  fenceStatus(ui['fence-shape'].value === 'circle' ? 'Set the radius in feet. Tap the map or use your current position to place the center.' :
    'Tap the map or add your current position. Add at least three corners in boundary order.');
}
ui['fence-shape'].addEventListener('change', () => {
  if (!draftFence || savingFences) return;
  draftFence.length = 0;
  fenceDrawingHint();
  renderFence();
});
ui['fence-radius'].addEventListener('input', renderFence);
function addFenceCorner(point) {
  if (!draftFence || savingFences) return;
  if (ui['fence-shape'].value === 'circle') {
    draftFence = [point];
    fenceStatus('Center set. Adjust the radius or tap to move the center.');
    renderFence();
    return;
  }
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
  return Boolean((demoTimer || active || wifiOnline) && fenceTrust && !fixLost && lastFixAt !== null && Date.now() - lastFixAt <= 10000);
}
ui['add-fence-fix'].addEventListener('click', () => {
  if (freshFenceFix()) addFenceCorner(latestPoint);
});
ui['undo-corner'].addEventListener('click', () => {
  draftFence.pop();
  fenceDrawingHint();
  renderFence();
});
ui['cancel-fence'].addEventListener('click', finishFenceEdit);
ui['save-fence'].addEventListener('click', async () => {
  const circle = ui['fence-shape'].value === 'circle';
  const center = draftFence?.[0];
  const radiusFeet = ui['fence-radius'].valueAsNumber;
  if (circle ? !validCircle(center, radiusFeet) : !validFence(draftFence)) {
    fenceStatus(circle ? 'Choose a center and a radius from 1 to 100,000 feet.' :
      'Use distinct corners around a single boundary with no crossing edges.');
    return;
  }
  const name = ui['fence-name'].value.trim();
  if (!name) {
    fenceSaveStatus('Enter a name before saving.');
    return;
  }
  if (draftRevision !== fenceBook.revision) {
    fenceSaveStatus('Presets changed on another device. Cancel and start a new edit.');
    return;
  }
  const presets = [...fenceBook.presets];
  const active = draftIndex < 0 ? presets.length : draftIndex;
  const mode = ui['fence-mode'].value;
  presets[active] = circle ? { name, mode, shape: 'circle', center, radiusFeet } : { name, mode, points: draftFence };
  if (await saveFenceBook({ ...fenceBook, presets, active })) finishFenceEdit();
});
ui['fence-preset'].addEventListener('change', () => saveFenceBook({ ...fenceBook, active: Number(ui['fence-preset'].value) }));
ui['collar-fence-beeps'].addEventListener('click', () =>
  saveFenceBook({ ...fenceBook, collarBeeps: !fenceBook.collarBeeps }));
ui['show-fence'].addEventListener('click', () => map.fitBounds(fenceLayer.getBounds(), { padding: [24, 24], maxZoom: 22 }));
ui['remove-fence'].addEventListener('click', () => {
  const presets = fenceBook.presets.filter((_, index) => index !== fenceBook.active);
  saveFenceBook({ ...fenceBook, presets, active: -1 });
});
ui['export-fences'].addEventListener('click', () => {
  const exported = !fenceBook.presets.length && legacyFence && !fenceBook.revision ?
    { revision: 0, active: 0, presets: [{ name: 'Original fence', mode: 'inside', points: legacyFence }] } : fenceBook;
  ui['fence-code'].value = JSON.stringify(exported);
  ui['fence-code'].focus();
  ui['fence-code'].select();
});
ui['import-fences'].addEventListener('click', async () => {
  try {
    const imported = JSON.parse(ui['fence-code'].value);
    if (!validFenceBook(imported) || !imported.presets.length) throw new Error('Invalid fence code');
    const presets = [...fenceBook.presets, ...imported.presets];
    if (presets.length > 6) {
      fenceSaveStatus('There is room for six presets. Remove one before importing more.');
      return;
    }
    const active = fenceBook.active < 0 && imported.active >= 0 ? fenceBook.presets.length + imported.active : fenceBook.active;
    if (await saveFenceBook({ ...fenceBook, presets, active })) ui['fence-code'].value = '';
  } catch {
    fenceSaveStatus('Paste a complete fence code from the other dashboard.');
  }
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
  latestPoint = undefined;
  latestErrorM = undefined;
  uncertaintyRings?.clearLayers();
  movement.reset();
  lastFixAt = null;
  fixLost = false;
  qualityMessage = '';
  fenceTrust = false;
  usbGps.reset();
  lastGgaAt = 0;
  usbError = undefined;
  pendingUsbFix = undefined;
  clearTimeout(usbFixTimer);
  resetFenceMonitor();
  for (const key of ['latitude', 'longitude', 'satellites', 'updated', 'gps-quality', 'hdop', 'gps-error', 'gps-margin']) ui[key].textContent = '—';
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
  if ((!live || stale) && !demoTimer && fenceTrust) ui['gps-quality'].textContent = 'Stale';
  if (stale || (!live && !demoTimer)) {
    uncertaintyRings?.clearLayers();
    ui['gps-error'].textContent = ui['gps-margin'].textContent = '—';
  }
  ui['add-fence-fix'].disabled = !freshFenceFix();
  if (!demoTimer && (!live || old || !fenceTrust || lastFixAt === null)) resetFenceMonitor();
  marker?.setStyle({ fillColor: old || (!live && !demoTimer) ? '#a06a1b' : '#2074cf' });
  if (lastFixAt === null) {
    ui.fix.textContent = qualityMessage || (fixLost ? 'GPS is searching for satellites. Try a clear view of the sky.' : 'Waiting for a position.');
  } else if (demoTimer) {
    ui.fix.textContent = 'Simulated GPS fix';
  } else if (!live) {
    ui.fix.textContent = `Last known position · ${trackerWeb ? 'tracker unreachable' : 'USB disconnected'}`;
  } else {
    ui.fix.textContent = old ? `Last known position · ${qualityMessage || 'awaiting a fresh fix'}` : 'GPS position received';
  }
}

function showUncertainty(point, radiusFeet) {
  if (!uncertaintyRings) return;
  const layers = uncertaintyRings.getLayers();
  if (layers.length) {
    for (const layer of layers) layer.setLatLng(point).setRadius(radiusFeet * .3048 * layer.options.ringScale);
    return;
  }
  uncertaintyRings.addTo(map);
  for (const ringScale of [1, .7, .4]) {
    const outer = ringScale === 1;
    leaflet.circle(point, {
      pane: 'gps-uncertainty', radius: radiusFeet * .3048 * ringScale, ringScale, interactive: false,
      stroke: outer, color: '#419bf1', weight: 1.5, dashArray: '3 4', fillColor: '#4aabff', fillOpacity: outer ? .16 : .14,
    }).addTo(uncertaintyRings);
  }
}

function showPosition(reading, { trusted = true, receiverFix = reading.hasFix, outsideConfirmed, sampleId,
  horizontalErrorM, accuracyPending = false } = {}) {
  if (reading.satellites !== null) ui.satellites.textContent = reading.satellites;
  ui.hdop.textContent = reading.hdop > 0 ? reading.hdop.toFixed(1) : '—';
  fenceTrust = reading.hasFix && trusted;
  ui['gps-quality'].textContent = demoTimer ? 'Simulated' : fenceTrust ? 'Reliable' : reading.hasFix ? 'Unavailable' : receiverFix ? 'Unreliable' : 'No fix';
  fixLost = !reading.hasFix;
  latestErrorM = fenceTrust && Number.isFinite(horizontalErrorM) && horizontalErrorM > 0 ? horizontalErrorM : undefined;
  ui['gps-error'].textContent = latestErrorM ? `${(latestErrorM / .3048).toFixed(1)} ft RMS` : '—';
  const margin = fenceMarginFeet(latestErrorM);
  ui['gps-margin'].textContent = !fenceTrust || demoTimer || accuracyPending ? '—' : `${Math.ceil(margin)} ft${latestErrorM ? '' : ' fallback'}`;
  if (!latestErrorM) uncertaintyRings?.clearLayers();
  if (reading.hasFix) {
    const { latitude, longitude } = reading;
    const point = [latitude, longitude];
    latestPoint = point;
    latestSample = sampleId;
    if (map && !marker) {
      polyline = leaflet.polyline([], { color: '#2074cf', weight: 4 }).addTo(map);
      marker = leaflet.circleMarker(point, { radius: 9, color: '#fff', weight: 3, fillOpacity: 1 }).addTo(map);
      map.setView(point, 16);
      ui.center.disabled = false;
    }
    if (demoTimer || movement.sample(point, reading.hdop, performance.now(), sampleId)) {
      trail.push(point);
      if (trail.length > 300) trail.shift();
      polyline?.setLatLngs(trail);
    }
    marker?.setLatLng(point);
    if (latestErrorM) showUncertainty(point, margin);
    lastFixAt = Date.now();
    ui.latitude.textContent = latitude.toFixed(6);
    ui.longitude.textContent = longitude.toFixed(6);
    ui.updated.textContent = new Date(lastFixAt).toLocaleTimeString();
    if (fenceTrust && !accuracyPending) evaluateFence(point, outsideConfirmed, sampleId);
  } else movement.pause();
  updateFixStatus();
}

function publishUsbFix(horizontalErrorM) {
  if (!pendingUsbFix) return;
  clearTimeout(usbFixTimer);
  const fix = pendingUsbFix;
  pendingUsbFix = undefined;
  showPosition(fix, { horizontalErrorM, sampleId: fix.epoch ?? undefined });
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
  if (reading?.type === 'GST') {
    usbError = { ...reading, receivedAt: performance.now() };
    if (reading.epoch && pendingUsbFix?.epoch === reading.epoch) publishUsbFix(reading.horizontalErrorM);
  } else if (reading?.type === 'GGA') {
    lastGgaAt = Date.now();
    const trusted = usbGps.sample(reading, performance.now());
    if (trusted) publishUsbFix();
    else {
      clearTimeout(usbFixTimer);
      pendingUsbFix = undefined;
    }
    qualityMessage = reading.hasFix && !trusted ? 'Waiting for a reliable GPS fix' : '';
    if (!trusted) showPosition({ ...reading, hasFix: false }, { receiverFix: reading.hasFix });
    else {
      pendingUsbFix = reading;
      if (reading.epoch && usbError?.epoch === reading.epoch && performance.now() - usbError.receivedAt < 5000) {
        publishUsbFix(usbError.horizontalErrorM);
      } else usbFixTimer = setTimeout(publishUsbFix, 300);
    }
  } else if (reading && Date.now() - lastGgaAt > 5000) {
    qualityMessage = '';
    showPosition(reading, { trusted: false });
  }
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
    clearTimeout(usbFixTimer);
    pendingUsbFix = undefined;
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
    const { gga, utc, chipC, version, trusted, latitude, longitude, hdop, fenceRevision, fenceOutside, sample,
      directClients, uptimeSeconds, horizontalErrorM, accuracyPending, rssi, snr, batteryMv, receiverFix,
      satellites } = await response.json();
    const raw = typeof gga === 'string' ? parseGpsLine(gga) : null;
    wifiOnline = true;
    showConnection(loraBase ? 'LoRa connected' : 'Wi-Fi connected', loraBase ? 'Receiving collar updates through the USB base station.' :
      directWifi ? 'Connected to the tracker’s own Wi-Fi.' : 'Receiving updates directly from the tracker.');
    const details = ui['connection-details'];
    details.hidden = !loraBase && !Number.isInteger(uptimeSeconds);
    if (loraBase) {
      const volts = batteryMv > 0 ? ` · Battery ${(batteryMv / 1000).toFixed(2)} V` : '';
      details.textContent = `${rssi} dBm RSSI · ${snr} dB SNR${volts}`;
    } else if (!details.hidden) {
      const uptime = `${Math.floor(uptimeSeconds / 60)}m ${uptimeSeconds % 60}s uptime`;
      details.textContent = directClients >= 0 ? `${directClients} connected ${directClients === 1 ? 'device' : 'devices'} · ${uptime}` : uptime;
    }
    ui['tracker-time'].textContent = utc >= 0 ? new Date(utc * 1000).toISOString().slice(11, 19) : '—';
    ui['chip-temperature'].textContent = Number.isFinite(chipC) ? `${chipC.toFixed(1)} °C` : '—';
    ui['firmware-version'].textContent = version ? `v${version}` : '—';
    if (sharedFences) await refreshFences(fenceRevision);
    const accepted = trusted === true && Number.isFinite(latitude) && Number.isFinite(longitude);
    const hasFix = receiverFix ?? raw?.hasFix ?? false;
    qualityMessage = hasFix && !accepted ? 'Waiting for a reliable GPS fix' : '';
    const count = loraBase ? (satellites >= 0 ? satellites : null) : raw?.satellites ?? null;
    if (count === null) ui.satellites.textContent = '—';
    showPosition({ hasFix: accepted, latitude, longitude, satellites: count, hdop }, {
      receiverFix: hasFix, outsideConfirmed: fenceOutside, sampleId: sample, horizontalErrorM, accuracyPending,
    });
  } catch {
    wifiOnline = false;
    ui['connection-details'].hidden = true;
    movement.pause();
    showConnection('Disconnected', loraBase ? 'Waiting for fresh LoRa packets from the collar.' : 'Tracker unreachable. Reconnecting…');
    for (const key of ['satellites', 'hdop', 'gps-quality', 'tracker-time', 'chip-temperature']) ui[key].textContent = '—';
    updateFixStatus();
  } finally {
    setTimeout(pollTracker, 1500);
  }
}

if (trackerWeb) {
  showConnection('Connecting…', loraBase ? 'Waiting for a LoRa packet from the USB base station.' : 'Waiting for the tracker to respond.');
  pollTracker();
} else if (!serialSupported) {
  ui.connect.disabled = true;
  showConnection('Disconnected', 'Open this page in desktop Chrome or Edge to connect over USB.');
}
setInterval(updateFixStatus, 1000);
