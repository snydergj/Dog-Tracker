import assert from 'node:assert/strict';
import { trackTrailMovement } from '../dist/gps.mjs';

const trail = trackTrailMovement();
const point = (north, east = 0) => [north / 111195.08, east / 111195.08];
assert.equal(trail.sample(point(0), 1, 0, 1), true);

// Stationary drift and one-off jumps leave the trail at its initial point.
for (const [i, position] of [point(2, 3), point(-4), point(7), point(-8), point(0, 5)].entries()) {
  assert.equal(trail.sample(position, 1, 1000 + i * 1000, i + 2), false);
}

// A repeated Wi-Fi poll is still one fix. Consistent walking extends the line.
assert.equal(trail.sample(point(7), 1, 6000, 7), false);
assert.equal(trail.sample(point(7), 1, 6500, 7), false);
assert.equal(trail.sample(point(9), 1, 7000, 8), false);
assert.equal(trail.sample(point(11), 1, 8000, 9), true);

// Weaker accepted geometry uses a larger radius, and a lost fix clears pending motion.
assert.equal(trail.sample(point(19), 2.5, 9000, 10), false);
assert.equal(trail.sample(point(22), 2.5, 10000, 11), false);
trail.pause();
assert.equal(trail.sample(point(25), 2.5, 11000, 12), false);
assert.equal(trail.sample(point(27), 2.5, 18000, 13), false);
assert.equal(trail.sample(point(29), 2.5, 19000, 14), false);
assert.equal(trail.sample(point(31), 2.5, 20000, 15), true);
