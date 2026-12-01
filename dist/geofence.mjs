const epsilon = 1e-12;
const earthRadiusFeet = 6371008.8 / 0.3048;

function validPoint(point) {
  return Array.isArray(point) && point.length === 2 && point.every(Number.isFinite) &&
    Math.abs(point[0]) <= 90 && Math.abs(point[1]) <= 180;
}

export function validCircle(center, radiusFeet) {
  return validPoint(center) && Number.isFinite(radiusFeet) && radiusFeet >= 1 && radiusFeet <= 100000;
}

// Positive on the outside, negative on the inside.
export function circleBoundaryFeet(point, center, radiusFeet) {
  const radians = Math.PI / 180;
  const halfLat = (point[0] - center[0]) * radians / 2;
  const halfLon = (point[1] - center[1]) * radians / 2;
  const arc = Math.sin(halfLat) ** 2 + Math.cos(point[0] * radians) * Math.cos(center[0] * radians) * Math.sin(halfLon) ** 2;
  return 2 * earthRadiusFeet * Math.asin(Math.sqrt(Math.min(1, arc))) - radiusFeet;
}

function orientation(a, b, p) {
  const cross = (b[1] - a[1]) * (p[0] - a[0]) - (b[0] - a[0]) * (p[1] - a[1]);
  return Math.abs(cross) <= epsilon ? 0 : Math.sign(cross);
}

function onSegment(a, b, point) {
  return orientation(a, b, point) === 0 && point.every((value, axis) =>
    value >= Math.min(a[axis], b[axis]) && value <= Math.max(a[axis], b[axis]));
}

function intersects(a, b, c, d) {
  return onSegment(a, b, c) || onSegment(a, b, d) || onSegment(c, d, a) || onSegment(c, d, b) ||
    (orientation(a, b, c) * orientation(a, b, d) < 0 && orientation(c, d, a) * orientation(c, d, b) < 0);
}

export function validFence(points) {
  if (!Array.isArray(points) || points.length < 3 || points.length > 40 ||
      !points.every(validPoint) ||
      new Set(points.map(point => point.join(','))).size !== points.length) return false;
  const longitudes = points.map(point => point[1]);
  if (Math.max(...longitudes) - Math.min(...longitudes) >= 180) return false;

  const origin = points[0];
  let area = 0;
  for (let i = 0; i < points.length; i++) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    area += (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0]);
    for (let j = i + 2; j < points.length; j++) {
      if (i === 0 && j === points.length - 1) continue;
      if (intersects(a, b, points[j], points[(j + 1) % points.length])) return false;
    }
  }
  return Math.abs(area) > epsilon;
}

export function insideFence(point, points) {
  const [latitude, longitude] = point;
  let inside = false;
  for (let i = 0, j = points.length - 1; i < points.length; j = i++) {
    const a = points[j];
    const b = points[i];
    if (onSegment(a, b, point)) return true;
    if ((a[0] > latitude) !== (b[0] > latitude) &&
        longitude < a[1] + (b[1] - a[1]) * (latitude - a[0]) / (b[0] - a[0])) inside = !inside;
  }
  return inside;
}

export function fenceDistanceFeet(point, points) {
  const [latitude, longitude] = point;
  const radians = Math.PI / 180;
  const feetPerDegree = earthRadiusFeet * radians;
  const eastScale = feetPerDegree * Math.cos(latitude * radians);
  const reference = points[0][1];
  const longitudeOffset = ((reference - longitude + 540) % 360) - 180;
  const projected = points.map(([lat, lon]) => [
    (lon - reference + longitudeOffset) * eastScale,
    (lat - latitude) * feetPerDegree,
  ]);
  let nearest = Infinity;
  for (let i = 0; i < projected.length; i++) {
    const [x, y] = projected[i];
    const [endX, endY] = projected[(i + 1) % projected.length];
    const dx = endX - x;
    const dy = endY - y;
    const lengthSquared = dx * dx + dy * dy;
    const fraction = lengthSquared ? Math.max(0, Math.min(1, -(x * dx + y * dy) / lengthSquared)) : 0;
    nearest = Math.min(nearest, Math.hypot(x + fraction * dx, y + fraction * dy));
  }
  return nearest;
}

export function fenceMarginFeet(horizontalErrorM) {
  return Number.isFinite(horizontalErrorM) && horizontalErrorM > 0 ? Math.max(5, 2 * horizontalErrorM / .3048) : 20;
}

export function trackFenceCrossings() {
  let outsideAt = null;
  let lastReading = null;
  let lastSample;
  let count = 0;
  return {
    reset() { outsideAt = lastReading = null; lastSample = undefined; count = 0; },
    sample(inside, now, sampleId) {
      if (inside || lastReading === null || now - lastReading > 5000) {
        outsideAt = null;
        lastSample = undefined;
        count = 0;
      }
      lastReading = now;
      if (inside) return 'inside';
      outsideAt ??= now;
      if (sampleId === undefined || lastSample !== sampleId) count++;
      lastSample = sampleId;
      return count >= 3 && now - outsideAt >= 3000 ? 'outside' : 'checking';
    },
  };
}

export function trackFenceAlerts() {
  const thresholds = [20, 10, 5, 0];
  let announced = 0;
  return {
    reset() { announced = 0; },
    sample(inside, distance, outsideConfirmed) {
      if (inside) {
        // Give each threshold a little room to rearm after the dog retreats.
        while (announced && distance > thresholds[announced - 1] + 3) announced--;
      }
      let level = 0;
      if (!inside && outsideConfirmed) level = 4;
      else if (inside) level = thresholds.filter(threshold => threshold > 0 && distance <= threshold).length;
      if (level <= announced) return 0;
      announced = level;
      return level;
    },
  };
}
