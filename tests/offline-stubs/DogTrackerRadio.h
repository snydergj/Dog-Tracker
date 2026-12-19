#pragma once
#include <cstddef>
#include <cstdint>
namespace trackerRadio {
inline unsigned cueCount = 0;
inline bool lastFast = false;
inline void setFenceInstaller(bool (*)(const uint8_t *, size_t)) {}
inline bool localCue(bool fast) { ++cueCount; lastFast = fast; return true; }
}
