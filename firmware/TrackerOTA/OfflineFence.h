#pragma once
#include <Preferences.h>
#include <DogTrackerRadio.h>
#include "FenceMonitor.h"
#include <math.h>
#include <deque>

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
struct Observation { uint32_t at; double distance; };
std::deque<Observation> approaches[2];
std::deque<Observation> returns;
uint32_t nearAt[2]{};
unsigned announced[2]{};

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
  for (unsigned i = 0; i < 2; ++i) {
    monitors[i] = next[i];
    monitors[i].confirmationSamples = 2;
    monitors[i].confirmationMs = 2000;
    approaches[i].clear(); nearAt[i] = announced[i] = 0;
  }
  returns.clear();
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
  // Waiting for GST is part of every normal fix, not a loss of GPS.
  // Preserve crossing history but do not issue a cue while accuracy is pending.
  if (gps.trusted(now) && gps.estimatingAccuracy(now)) return;
  light = FenceLight::Neutral; feet = NAN;
  if (!gps.trusted(now) || gps.horizontalErrorMeters(now) > 4 || !count) {
    historyAt = 0;
    returns.clear();
    for (unsigned i = 0; i < 2; ++i) {
      monitors[i].reset(); approaches[i].clear(); nearAt[i] = 0;
    }
    return;
  }
  const bool fresh = lastSample != gps.sampleId();
  unsigned level = 0;
  for (unsigned i = 0; i < count; ++i) {
    const FenceLight candidate = monitors[i].update(gps, now);
    if (candidate > light || (candidate == light && (!isfinite(feet) || monitors[i].distanceFeet() > feet))) {
      light = candidate; feet = static_cast<float>(monitors[i].distanceFeet());
    }
    if (fresh) {
      const double distance = monitors[i].distanceFeet();
      const double margin = gps.fenceMarginFeet(now);
      auto &history = approaches[i];
      while (!history.empty() && now - history.front().at > 8000) history.pop_front();
      if (distance > margin) { history.clear(); nearAt[i] = 0; }
      else if (fabs(distance) <= margin) nearAt[i] = 0;
      else {
        const double clearance = -distance - margin;
        const double thresholds[] = {20, 10, 5, 0};
        while (announced[i] && clearance > thresholds[announced[i] - 1] + 3) --announced[i];
        const unsigned near = (clearance <= 20) + (clearance <= 10) + (clearance <= 5);
        bool approaching = false;
        for (const auto &old : history)
          if (now - old.at >= 2000 && distance - old.distance > fmax(5, margin / 2)) approaching = true;
        history.push_back({now, distance});
        if (!near) nearAt[i] = 0;
        else if (!nearAt[i]) nearAt[i] = now;
        if (near > announced[i] && approaching && nearAt[i] && now - nearAt[i] >= 2000) {
          announced[i] = near;
          level = max(level, near);
        }
      }
      if (candidate == FenceLight::Outside) announced[i] = 4;
    }
  }
  lastSample = gps.sampleId();
  double distance = feet;
  if (hasBase) {
    const Coordinates p = gps.position();
    distance = hypot((p.latitude - base.latitude) * 364813.0,
                     (p.longitude - base.longitude) * 364813.0 * cos(p.latitude * 0.01745329252));
  }
  if (feet <= gps.fenceMarginFeet(now)) returns.clear();
  else if (fresh) {
    while (!returns.empty() && now - returns.front().at > 12000) returns.pop_front();
    if (!returns.empty() && returns.front().distance - distance > fmax(5, gps.fenceMarginFeet(now) / 2) &&
        returns.back().distance - distance > 1) returningAt = now;
    returns.push_back({now, distance});
  }
  if (!cues || (lastCue && now - lastCue < 6000)) return;
  const bool outside = light == FenceLight::Outside && (!returningAt || now - returningAt >= 10000);
  // Approach cues require actual movement while the uncertainty envelope remains inside.
  if (outside || level) {
    if (trackerRadio::localCue(outside)) lastCue = now;
  }
}
}
