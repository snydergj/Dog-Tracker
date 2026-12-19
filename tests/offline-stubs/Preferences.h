#pragma once
#include <cstdint>
#include <cstddef>
#include <cstring>
#include <cstdlib>
#include <algorithm>
using std::max;
class Preferences {
 public:
  bool begin(const char *, bool) { return true; }
  size_t putBytes(const char *, const void *, size_t size) { return size; }
  size_t getBytesLength(const char *) { return 0; }
  size_t getBytes(const char *, void *, size_t) { return 0; }
};
