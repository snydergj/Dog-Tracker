#pragma once
#include <Preferences.h>
#include <DogTrackerRadio.h>
#include "FenceMonitor.h"
#include <math.h>

namespace offlineFence {
Preferences store;
FenceMonitor monitors[2];
unsigned count;
bool installed;
bool cues;
Coordinates base;
bool hasBase;
FenceLight light = FenceLight::Neutral;
float feet = NAN;
uint32_t lastSample;
uint32_t lastCue;
uint32_t returningAt;
uint32_t historyAt;
double historyDistance;
double historyBoundary;

bool decode(const uint8_t *data, size_t size, FenceMonitor *next) {
  if (size < 12 || data[0] != 1 || data[1] > 2 || data[2] > 1 || data[3]) return false;
  int32_t origin[2];
  memcpy(origin, data + 4, 8);
  if (origin[0] != INT32_MAX && (llabs(static_cast<long long>(origin[0])) > 900000000 ||
                               llabs(static_cast<long long>(origin[1])) > 1800000000)) return false;
  size_t offset = 12;
  for (unsigned i = 0; i < data[1]; ++i) {
    if (offset + 6 > size) return false;
    const unsigned mode = data[offset++], vertices = data[offset++];
    float radius;
    memcpy(&radius, data + offset, 4); offset += 4;
    if (mode > 1 || !isfinite(radius) || radius < 0 || radius > 100000 ||
        (radius > 0 ? vertices != 1 || radius < 1 : vertices < 3 || vertices > 40) ||
        offset + vertices * 8 > size) return false;
    next[i].keepOut = mode;
    next[i].radiusFeet = radius;
    next[i].count = vertices;
    for (unsigned j = 0; j < vertices; ++j) {
      int32_t point[2]; memcpy(point, data + offset, 8); offset += 8;
      if (llabs(static_cast<long long>(point[0])) > 900000000 ||
          llabs(static_cast<long long>(point[1])) > 1800000000) return false;
      next[i].points[j] = {point[0] / 1e7, point[1] / 1e7};
    }
  }
  return offset == size;
}

void activate(const uint8_t *data, FenceMonitor *next) {
  count = data[1]; cues = data[2]; installed = true;
  for (unsigned i = 0; i < 2; ++i) monitors[i] = next[i];
  int32_t origin[2]; memcpy(origin, data + 4, 8);
  hasBase = origin[0] != INT32_MAX;
  base = {origin[0] / 1e7, origin[1] / 1e7};
  light = FenceLight::Neutral; feet = NAN;
  lastSample = lastCue = returningAt = historyAt = 0;
}

bool install(const uint8_t *data, size_t size) {
  FenceMonitor next[2];
  if (!decode(data, size, next) || store.putBytes("scheme", data, size) != size) return false;
  activate(data, next);
  return true;
}

void begin() {
  if (!store.begin("offline-fences", false)) return;
  uint8_t data[768];
  const size_t size = store.getBytesLength("scheme");
  FenceMonitor next[2];
  if (size && size <= sizeof(data) && store.getBytes("scheme", data, size) == size && decode(data, size, next))
    activate(data, next);
  trackerRadio::setFenceInstaller(install);
}

void update(const GpsStatus &gps, uint32_t now) {
  if (!installed) return;
  light = FenceLight::Neutral; feet = NAN;
  if (!gps.trusted(now) || gps.estimatingAccuracy(now) || gps.horizontalErrorMeters(now) > 4 || !count) {
    historyAt = 0;
    for (auto &monitor : monitors) monitor.reset();
    return;
  }
  unsigned level = 0;
  for (unsigned i = 0; i < count; ++i) {
    const FenceLight candidate = monitors[i].update(gps, now);
    if (candidate > light || (candidate == light && (!isfinite(feet) || monitors[i].distanceFeet() > feet))) {
      light = candidate; feet = monitors[i].distanceFeet();
    }
    level = max(level, monitors[i].alertLevel());
  }
  const bool fresh = lastSample != gps.sampleId();
  lastSample = gps.sampleId();
  double distance = feet;
  if (hasBase) {
    const Coordinates p = gps.position();
    distance = hypot((p.latitude - base.latitude) * 364813.0,
                     (p.longitude - base.longitude) * 364813.0 * cos(p.latitude * 0.01745329252));
  }
  bool approaching = false;
  if (fresh) {
    if (historyAt && now - historyAt >= 2000 && now - historyAt <= 12000) {
      const double threshold = fmax(5, gps.fenceMarginFeet(now) / 2);
      approaching = feet - historyBoundary > threshold;
      if (light == FenceLight::Outside && historyDistance - distance > threshold) returningAt = now;
    }
    if (!historyAt || now - historyAt >= 6000) { historyAt = now; historyDistance = distance; historyBoundary = feet; }
  }
  if (!cues || now - lastCue < 6000) return;
  const bool outside = light == FenceLight::Outside && (!returningAt || now - returningAt >= 10000);
  // Approach cues require actual movement while the uncertainty envelope remains inside.
  if (outside || (fresh && light == FenceLight::Near && feet < -gps.fenceMarginFeet(now) && approaching)) {
    if (trackerRadio::localCue(outside)) lastCue = now;
  }
}
}
