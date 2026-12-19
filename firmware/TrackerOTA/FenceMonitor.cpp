#include "FenceMonitor.h"

#include <math.h>

namespace {
constexpr double kRadians = 0.017453292519943295;
constexpr double kEarthRadiusFeet = 6371008.8 / 0.3048;
constexpr double kApproachFeet[] = {20, 10, 5, 0};

double circleBoundaryFeet(Coordinates point, Coordinates center, double radius) {
  const double north = sin((point.latitude - center.latitude) * kRadians / 2);
  const double east = sin((point.longitude - center.longitude) * kRadians / 2);
  const double arc = north * north + cos(point.latitude * kRadians) * cos(center.latitude * kRadians) * east * east;
  return 2 * kEarthRadiusFeet * asin(sqrt(fmin(1, arc))) - radius;
}

double polygonBoundaryFeet(Coordinates point, const Coordinates *points, unsigned count) {
  constexpr double kFeetPerDegree = kEarthRadiusFeet * kRadians;
  const double east = kFeetPerDegree * cos(point.latitude * kRadians);
  const double reference = points[0].longitude;
  const double offset = remainder(reference - point.longitude, 360);
  double distance = INFINITY;
  bool inside = false;
  for (unsigned i = 0; i < count; ++i) {
    const Coordinates a = points[i];
    const Coordinates b = points[(i + 1) % count];
    const double x = (a.longitude - reference + offset) * east;
    const double y = (a.latitude - point.latitude) * kFeetPerDegree;
    const double dx = (b.longitude - a.longitude) * east;
    const double dy = (b.latitude - a.latitude) * kFeetPerDegree;
    const double lengthSquared = dx * dx + dy * dy;
    const double fraction = lengthSquared > 0 ? fmax(0, fmin(1, -(x * dx + y * dy) / lengthSquared)) : 0;
    distance = fmin(distance, hypot(x + fraction * dx, y + fraction * dy));
    if ((y > 0) != (y + dy > 0) && x - y * dx / dy > 0) inside = !inside;
  }
  return inside ? -distance : distance;
}
}

void FenceMonitor::reset() {
  sampleId_ = outsideAt_ = outsideCount_ = announced_ = alertLevel_ = 0;
  marginFeet_ = 0;
  light_ = FenceLight::Neutral;
}

FenceLight FenceMonitor::update(const GpsStatus &gps, uint32_t now) {
  alertLevel_ = 0;
  if ((radiusFeet == 0 && count < 3) || !gps.trusted(now)) {
    sampleId_ = outsideAt_ = outsideCount_ = 0;
    marginFeet_ = 0;
    light_ = FenceLight::Neutral;
    return light_;
  }
  if (gps.estimatingAccuracy(now)) return light_;
  const double margin = gps.fenceMarginFeet(now);
  const bool newSample = sampleId_ != gps.sampleId();
  if (!newSample && margin == marginFeet_) return light_;
  sampleId_ = gps.sampleId();
  marginFeet_ = margin;
  const Coordinates point = gps.position();
  const double boundary = radiusFeet > 0 ? circleBoundaryFeet(point, points[0], radiusFeet) : polygonBoundaryFeet(point, points, count);
  const double clearance = keepOut ? boundary : -boundary;
  distanceFeet_ = -clearance;
  unsigned level = 0;
  if (clearance >= -margin) {
    outsideCount_ = 0;
    light_ = clearance - margin <= 20 ? FenceLight::Near : FenceLight::Inside;
    if (clearance > margin) {
      const double safeClearance = clearance - margin;
      while (announced_ && safeClearance > kApproachFeet[announced_ - 1] + 3) --announced_;
      while (level < 3 && safeClearance <= kApproachFeet[level]) ++level;
    }
  } else {
    if (!outsideCount_) outsideAt_ = now;
    if ((newSample || !outsideCount_) && outsideCount_ < confirmationSamples) ++outsideCount_;
    light_ = outsideCount_ >= confirmationSamples && now - outsideAt_ >= confirmationMs ? FenceLight::Outside : FenceLight::Near;
    if (light_ == FenceLight::Outside) level = 4;
  }
  if (level > announced_) alertLevel_ = announced_ = level;
  return light_;
}
