import assert from 'node:assert/strict';
import { fenceDistanceFeet, insideFence, trackFenceAlerts, trackFenceCrossings } from '../dist/geofence.mjs';

const degreePerFoot = 0.3048 * 180 / (6371008.8 * Math.PI);
const point = (north, east) => [north * degreePerFoot, east * degreePerFoot];
const fence = [point(0, 0), point(0, 100), point(100, 100), point(100, 0)];
for (const [north, east, inside, distance] of [
  [20, 50, true, 20], [10, 50, true, 10], [5, 50, true, 5],
  [0, 50, true, 0], [-12, 50, false, 12], [-3, -4, false, 5],
]) {
  const position = point(north, east);
  assert.equal(insideFence(position, fence), inside);
  assert.ok(Math.abs(fenceDistanceFeet(position, fence) - distance) < .001);
}

const alerts = trackFenceAlerts();
assert.equal(alerts.sample(true, 30, false), 0);
assert.equal(alerts.sample(true, 20, false), 1);
assert.equal(alerts.sample(true, 20, false), 0);
assert.equal(alerts.sample(true, 10, false), 2);
assert.equal(alerts.sample(true, 5, false), 3);
assert.equal(alerts.sample(true, 6, false), 0);
assert.equal(alerts.sample(true, 5, false), 0);
assert.equal(alerts.sample(false, 7, false), 0);
assert.equal(alerts.sample(false, 7, true), 4);
assert.equal(alerts.sample(false, 12, true), 0);
assert.equal(alerts.sample(true, 25, false), 0);
assert.equal(alerts.sample(true, 5, false), 3);

const crossings = trackFenceCrossings();
assert.equal(crossings.sample(false, 1000), 'checking');
assert.equal(crossings.sample(false, 4000), 'outside');
assert.equal(crossings.sample(false, 10000), 'checking');
