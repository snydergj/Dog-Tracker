function position(latitude, longitude, satellites = null) {
  if (!Number.isFinite(latitude) || Math.abs(latitude) > 90 ||
      !Number.isFinite(longitude) || Math.abs(longitude) > 180) return null;
  return { hasFix: true, latitude, longitude, satellites };
}

function degrees(value, hemisphere, axis) {
  const digits = axis === 'latitude' ? 2 : 3;
  const directions = axis === 'latitude' ? 'NS' : 'EW';
  if (!new RegExp(`^\\d{${digits + 2}}(?:\\.\\d+)?$`).test(value) ||
      !hemisphere || !directions.includes(hemisphere) || hemisphere.length !== 1) return NaN;
  const minutes = Number(value.slice(digits));
  if (minutes >= 60) return NaN;
  const decimal = Number(value.slice(0, digits)) + minutes / 60;
  return 'SW'.includes(hemisphere) ? -decimal : decimal;
}

function fixEpoch(value) {
  const parts = value?.match(/^(\d{6})(?:\.(\d+))?$/);
  return parts ? parts[1] + (parts[2] ?? '').padEnd(3, '0').slice(0, 3) : null;
}

export function parseGpsLine(line) {
  const factory = line.match(/(?:^|[^a-z])LAT\s*:\s*([+-]?\d+(?:\.\d+)?),\s*LON\s*:\s*([+-]?\d+(?:\.\d+)?)(?:\s|$)/i);
  if (factory) {
    const [latitude, longitude] = factory.slice(1).map(Number);
    if (latitude === 0 && longitude === 0) return { hasFix: false, satellites: null };
    return position(latitude, longitude);
  }

  const sentence = line.match(/^\$([A-Z]{2}(GGA|RMC|GST),[^*]+)\*([0-9a-f]{2})$/i);
  if (!sentence) return null;
  const [, payload, type, checksum] = sentence;
  let calculated = 0;
  for (const character of payload) calculated ^= character.charCodeAt(0);
  if (calculated !== Number.parseInt(checksum, 16)) return null;

  const fields = payload.split(',');
  if (type.toUpperCase() === 'GST') {
    const errors = fields.slice(6, 8);
    if (errors.length !== 2 || !errors.every(error => /^\d+(?:\.\d+)?$/.test(error) && Number(error) <= 10000)) return null;
    const meters = Math.hypot(...errors.map(Number));
    return { type: 'GST', epoch: fixEpoch(fields[1]), horizontalErrorM: meters || null };
  }
  if (type.toUpperCase() === 'GGA') {
    const satellites = /^\d+$/.test(fields[7]) ? Number(fields[7]) : null;
    const hdop = Number(fields[8]) > 0 ? Number(fields[8]) : null;
    const reading = /^[1-9]\d*$/.test(fields[6]) && position(degrees(fields[2], fields[3], 'latitude'), degrees(fields[4], fields[5], 'longitude'), satellites);
    return { ...(reading || { hasFix: false, satellites }), hdop, type: 'GGA', epoch: fixEpoch(fields[1]) };
  }
  if (fields[2] !== 'A') return { hasFix: false, satellites: null };
  return position(degrees(fields[3], fields[4], 'latitude'), degrees(fields[5], fields[6], 'longitude'));
}

export function trackGpsQuality() {
  let previous;
  let count = 0;
  let trusted = false;
  const reset = () => { previous = undefined; count = 0; trusted = false; };
  return {
    reset,
    sample(reading, now) {
      if (!reading.hasFix || reading.satellites < 5 || !(reading.hdop > 0 && reading.hdop <= 2.5)) {
        reset();
        return false;
      }
      if (previous) {
        const elapsed = now - previous.time;
        const east = ((((reading.longitude - previous.longitude) + 540) % 360) - 180) * Math.cos(previous.latitude * Math.PI / 180);
        const meters = Math.hypot(reading.latitude - previous.latitude, east) * 111195.08;
        if (elapsed >= 5000 || meters > Math.max(12, 5 + elapsed * .009)) reset();
      }
      previous = { latitude: reading.latitude, longitude: reading.longitude, time: now };
      if (!trusted) trusted = ++count >= 3;
      return trusted;
    },
  };
}

export function trackTrailMovement() {
  let anchor;
  let firstOffset;
  let consecutive = 0;
  let lastAt;
  let lastSample;
  const clearCandidate = () => { firstOffset = undefined; consecutive = 0; };
  return {
    reset() {
      anchor = lastAt = lastSample = undefined;
      clearCandidate();
    },
    pause() { clearCandidate(); },
    sample(point, hdop, now, sampleId) {
      if (sampleId !== undefined && lastSample === sampleId && now - lastAt < 5000) return false;
      if (lastAt !== undefined && now - lastAt >= 5000) clearCandidate();
      lastSample = sampleId;
      lastAt = now;
      if (!anchor) {
        anchor = point;
        return true;
      }

      const north = (point[0] - anchor[0]) * 111195.08;
      const longitude = ((point[1] - anchor[1] + 540) % 360) - 180;
      const east = longitude * 111195.08 * Math.cos(anchor[0] * Math.PI / 180);
      const radius = Number.isFinite(hdop) && hdop > 0 ? Math.max(6, hdop * 4) : 8;
      const distance = Math.hypot(north, east);
      if (distance < radius) {
        clearCandidate();
        return false;
      }

      // Require the fixes to stay in roughly the same direction from the last point.
      if (firstOffset && north * firstOffset[0] + east * firstOffset[1] < .5 * distance) clearCandidate();
      firstOffset ??= [north / distance, east / distance];
      if (++consecutive < 3) return false;
      anchor = point;
      clearCandidate();
      return true;
    },
  };
}
