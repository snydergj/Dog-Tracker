#include "FenceMonitor.h"

#include <math.h>

void FenceMonitor::reset() {
  sampleId_ = outsideAt_ = outsideCount_ = 0;
  light_ = FenceLight::Neutral;
}

FenceLight FenceMonitor::update(const GpsStatus &gps, uint32_t now) {
  if (count < 3 || !gps.trusted(now)) {
    reset();
    return light_;
  }
  if (sampleId_ == gps.sampleId()) return light_;
  sampleId_ = gps.sampleId();
  const Coordinates point = gps.position();
  constexpr double kFeetPerDegree = 364813.2544;
  const double east = kFeetPerDegree * cos(point.latitude * 0.017453292519943295);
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
  const bool allowed = distance < .01 || (keepOut ? !inside : inside);
  if (allowed) {
    outsideCount_ = 0;
    light_ = distance <= 20 ? FenceLight::Near : FenceLight::Inside;
  } else {
    if (!outsideCount_) outsideAt_ = now;
    if (outsideCount_ < 3) ++outsideCount_;
    light_ = outsideCount_ >= 3 && now - outsideAt_ >= 3000 ? FenceLight::Outside : FenceLight::Near;
  }
  return light_;
}
