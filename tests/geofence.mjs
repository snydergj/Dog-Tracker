import assert from 'node:assert/strict';
import { circleBoundaryFeet, fenceDistanceFeet, fenceMarginFeet, insideFence, trackFenceAlerts, trackFenceCrossings, validCircle } from '../dist/geofence.mjs';
import { parseGpsLine } from '../dist/gps.mjs';

const degreePerFoot = 0.3048 * 180 / (6371008.8 * Math.PI);
const point = (north, east) => [north * degreePerFoot, east * degreePerFoot];
const fence = [point(0, 0), point(0, 100), point(100, 100), point(100, 0)];
assert.equal(validCircle(point(0, 0), 100), true);
assert.equal(validCircle([91, 0], 100), false);
assert.equal(validCircle(point(0, 0), 0), false);
assert.equal(validCircle(point(0, 0), 100001), false);
assert.equal(circleBoundaryFeet(point(0, 0), point(0, 0), 100), -100);
assert.ok(Math.abs(circleBoundaryFeet(point(105, 0), point(0, 0), 100) - 5) < .001);
assert.ok(Math.abs(circleBoundaryFeet([0, -179.9999], [0, 179.9999], 100) + 27.037) < .01);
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
assert.equal(crossings.sample(false, 1000, 1), 'checking');
assert.equal(crossings.sample(false, 2500, 2), 'checking');
assert.equal(crossings.sample(false, 4000, 2), 'checking');
assert.equal(crossings.sample(false, 4100, 3), 'outside');
assert.equal(crossings.sample(false, 10000), 'checking');

assert.equal(fenceMarginFeet(undefined), 20);
assert.equal(fenceMarginFeet(.1), 5);
assert.ok(Math.abs(fenceMarginFeet(5) - 32.8084) < .001);
assert.deepEqual(parseGpsLine('$GPGST,060845.00,0.6,,,,0.07,0.09,0.09*47'), {
  type: 'GST', epoch: '060845000', horizontalErrorM: Math.hypot(.07, .09),
});
assert.equal(parseGpsLine('$GPGST,060845.00,0.6,,,,0.07,0.09,0.09*46'), null);
