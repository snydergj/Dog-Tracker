#pragma once

#include "GpsStatus.h"

enum class FenceLight { Neutral, Inside, Near, Outside };

class FenceMonitor {
 public:
  Coordinates points[40]{};
  unsigned count = 0;
  double radiusFeet = 0;
  bool keepOut = false;
  bool beepOnFence = false;
  unsigned confirmationSamples = 3;
  uint32_t confirmationMs = 3000;

  void reset();
  FenceLight update(const GpsStatus &gps, uint32_t now);
  unsigned alertLevel() const { return alertLevel_; }
  double distanceFeet() const { return distanceFeet_; }

 private:
  uint32_t sampleId_ = 0;
  double marginFeet_ = 0;
  uint32_t outsideAt_ = 0;
  unsigned outsideCount_ = 0;
  FenceLight light_ = FenceLight::Neutral;
  unsigned announced_ = 0;
  unsigned alertLevel_ = 0;
  double distanceFeet_ = 0;
};
