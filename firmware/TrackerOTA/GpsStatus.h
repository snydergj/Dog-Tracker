#pragma once

#include <stdint.h>

struct Coordinates {
  double latitude;
  double longitude;
};

class GpsStatus {
 public:
  void consume(char character, uint32_t now);
  int satellites(uint32_t now) const;
  bool hasFix(uint32_t now) const;
  int secondsUtc(uint32_t now) const;
  const char *latestGga(uint32_t now) const;
  double hdop(uint32_t now) const;
  double horizontalErrorMeters(uint32_t now) const;
  double fenceMarginFeet(uint32_t now) const;
  bool estimatingAccuracy(uint32_t now) const;
  bool trusted(uint32_t now) const;
  Coordinates position() const { return position_; }
  uint32_t sampleId() const { return sampleId_; }

 private:
  void parse(uint32_t now);
  bool current(uint32_t now) const;
  void updatePosition(Coordinates point, uint32_t now);

  char sentence_[128]{};
  char latestGga_[128]{};
  unsigned length_ = 0;
  int satellites_ = -1;
  bool fix_ = false;
  uint32_t fixReceivedAt_ = 0;
  uint32_t accuracyWaitMs_ = 300;
  int fixEpoch_ = -1;
  int errorEpoch_ = -1;
  uint32_t errorAt_ = 0;
  double horizontalError_ = -1;
  double hdop_ = 0;
  uint32_t sampleId_ = 0;
  Coordinates position_{};
  Coordinates candidate_{};
  uint32_t candidateAt_ = 0;
  uint32_t positionAt_ = 0;
  unsigned candidateCount_ = 0;
  bool hasPosition_ = false;
  bool trusted_ = false;
  int clockSeconds_ = -1;
  uint32_t clockReceivedAt_ = 0;
};
