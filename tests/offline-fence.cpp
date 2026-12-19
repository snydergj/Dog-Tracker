#include "OfflineFence.h"
#include <cassert>
#include <string>
#include <cstdio>

void receive(GpsStatus &gps, const std::string &payload, uint32_t now) {
  unsigned checksum = 0;
  for (char c : payload) checksum ^= c;
  char suffix[8];
  snprintf(suffix, sizeof(suffix), "*%02X\r\n", checksum);
  for (char c : "$" + payload + suffix) gps.consume(c, now);
}

int main() {
  FenceMonitor next[2];
  next[0].radiusFeet = 10;
  next[0].points[0] = {41, -87};
  uint8_t config[12] = {1, 1, 1, 0};
  const int32_t noBase[2] = {INT32_MAX, INT32_MAX};
  memcpy(config + 4, noBase, sizeof(noBase));
  offlineFence::activate(config, next);
  GpsStatus gps;
  for (unsigned i = 0; i <= 10; ++i) {
    char gga[128], gst[128];
    snprintf(gga, sizeof(gga), "GNGGA,1234%02u.00,4100.005,N,08700.000,W,1,08,0.8,0,M,0,M,,", i);
    snprintf(gst, sizeof(gst), "GNGST,1234%02u.00,0.6,,,,0.2,0.2,0.8", i);
    receive(gps, gga, i * 1000);
    offlineFence::update(gps, i * 1000);
    receive(gps, gst, i * 1000 + 50);
    offlineFence::update(gps, i * 1000 + 50);
    if (i == 3) assert(offlineFence::light == FenceLight::Near && trackerRadio::cueCount == 0);
    if (i == 4) assert(offlineFence::light == FenceLight::Outside && trackerRadio::cueCount == 1);
  }
  assert(trackerRadio::cueCount == 2 && trackerRadio::lastFast);
  receive(gps, "GNGST,123410.00,0.6,,,,4,3,0.8", 10060);
  offlineFence::update(gps, 10060);
  assert(offlineFence::light == FenceLight::Neutral && trackerRadio::cueCount == 2);
}
