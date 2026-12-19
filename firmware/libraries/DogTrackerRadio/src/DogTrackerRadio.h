#pragma once

#include <Arduino.h>

namespace trackerRadio {

// Wire format v1. Both peers run on the little-endian ESP32-S3.
struct __attribute__((packed)) Reading {
  uint16_t schema;
  uint8_t flags;
  int8_t satellites;
  int32_t latitudeE7;
  int32_t longitudeE7;
  uint32_t sample;
  int32_t utc;
  uint16_t hdop100;
  uint16_t errorCm;
  uint16_t batteryMv;
};
static_assert(sizeof(Reading) == 26);
constexpr uint16_t kSchema = 1;
constexpr uint8_t kHasFix = 1;
constexpr uint8_t kTrusted = 2;
enum class FenceState : uint8_t { Unknown, Inside, Near, Outside };

bool begin(bool receiver);
bool send(const Reading &reading);
bool receive(Reading &reading, uint32_t &session, float &rssi, float &snr);
void serviceUsb(bool receiver);
void serviceSignals(bool receiver);
FenceState baseFence();
float baseFenceFeet();
bool loraOnly();
bool setLoraOnly(bool enabled);
using FenceInstaller = bool (*)(const uint8_t *, size_t);
void setFenceInstaller(FenceInstaller installer);
bool localCue(bool fast);

}  // namespace trackerRadio
