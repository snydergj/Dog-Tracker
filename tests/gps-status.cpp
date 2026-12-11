#include "GpsStatus.h"
#include "FenceMonitor.h"

#include <cassert>
#include <cstdio>
#include <cmath>
#include <string>

namespace {
void receive(GpsStatus &gps, const std::string &payload, uint32_t now, bool corrupt = false) {
  unsigned checksum = 0;
  for (const char character : payload) checksum ^= character;
  char suffix[6];
  std::snprintf(suffix, sizeof(suffix), "*%02X\r\n", checksum ^ (corrupt ? 1 : 0));
  for (const char character : "$" + payload + suffix) gps.consume(character, now);
}
}

int main() {
  GpsStatus gps;
  assert(gps.satellites(0) == -1 && !gps.hasFix(0) && gps.secondsUtc(0) == -1);
  assert(!*gps.latestGga(0));
  receive(gps, "GNGGA,235958.00,4100.000,N,08700.000,W,1,14,0.8,0,M,0,M,,", 500);
  assert(gps.satellites(500) == 14 && gps.hasFix(500));
  const std::string validGga = gps.latestGga(500);
  assert(validGga.find("$GNGGA,235958.00,4100.000,N,08700.000,W,1,14,") == 0);
  assert(validGga[validGga.size() - 3] == '*');
  assert(gps.secondsUtc(500) == 86398 && gps.secondsUtc(2500) == 0);
  receive(gps, "GPGGA,000001.00,,,,,0,00,9.9,,,,,,", 3500, true);
  assert(gps.satellites(3500) == 14 && gps.hasFix(3500));
  assert(validGga == gps.latestGga(3500));
  receive(gps, "GPGGA,000001.00,,,,,0,00,9.9,,,,,,", 3500);
  assert(gps.satellites(3500) == 0 && !gps.hasFix(3500));
  assert(std::string(gps.latestGga(3500)).find("$GPGGA,000001.00,,,,,0,00,") == 0);
  assert(gps.satellites(8500) == -1 && gps.secondsUtc(8500) == 6);
  assert(!*gps.latestGga(8500));

  for (const char character : "$" + std::string(150, 'X')) gps.consume(character, 9000);
  receive(gps, "GAGGA,080023,4100.000,N,08700.000,W,2,09,0.8,0,M,0,M,,", 9000);
  assert(gps.hasFix(9000) && gps.satellites(9000) == 9 && gps.secondsUtc(9000) == 28823);

  GpsStatus moving;
  FenceMonitor monitor;
  monitor.count = 4;
  monitor.points[0] = {41, -87.001};
  monitor.points[1] = {41, -86.999};
  monitor.points[2] = {41.001, -86.999};
  monitor.points[3] = {41.001, -87.001};
  constexpr auto inside = "GNGGA,123456.00,4100.005,N,08700.000,W,1,08,0.8,0,M,0,M,,";
  constexpr auto near = "GNGGA,123456.00,4100.001,N,08700.000,W,1,08,0.8,0,M,0,M,,";
  constexpr auto outside = "GNGGA,123456.00,4059.998,N,08700.000,W,1,08,0.8,0,M,0,M,,";
  constexpr auto smallError = "GNGST,123456.000,0.6,,,,0.2,0.2,0.8";
  constexpr auto wideError = "GNGST,123456.00,0.6,,,,4,3,0.8";
  receive(moving, inside, 0);
  receive(moving, inside, 1000);
  assert(!moving.trusted(1000) && monitor.update(moving, 1000) == FenceLight::Neutral);
  receive(moving, inside, 2000);
  assert(moving.estimatingAccuracy(2000));
  receive(moving, smallError, 2000);
  assert(moving.fenceMarginFeet(2000) == 5 && !moving.estimatingAccuracy(2000));
  assert(moving.trusted(2000) && moving.hdop(2000) == .8 && monitor.update(moving, 2000) == FenceLight::Inside);
  assert(monitor.alertLevel() == 0);
  receive(moving, near, 3000);
  assert(monitor.update(moving, 3000) == FenceLight::Near);
  assert(monitor.alertLevel() == 3);
  assert(monitor.update(moving, 3001) == FenceLight::Near && monitor.alertLevel() == 0);
  receive(moving, outside, 4000);
  receive(moving, smallError, 4000);
  assert(monitor.update(moving, 4000) == FenceLight::Near);
  assert(monitor.alertLevel() == 0);
  assert(monitor.update(moving, 7200) == FenceLight::Near);
  receive(moving, outside, 5500);
  assert(monitor.update(moving, 5500) == FenceLight::Near);
  receive(moving, outside, 7000);
  assert(monitor.update(moving, 7000) == FenceLight::Outside);
  assert(monitor.alertLevel() == 4);
  receive(moving, wideError, 7100);
  assert(moving.horizontalErrorMeters(7100) == 5);
  assert(monitor.update(moving, 7100) == FenceLight::Near);
  assert(monitor.alertLevel() == 0);
  receive(moving, smallError, 7200, true);
  assert(moving.horizontalErrorMeters(7200) == 5);
  receive(moving, "GNGGA,123456.00,4200.000,N,08700.000,W,1,08,0.8,0,M,0,M,,", 8000);
  assert(!moving.trusted(8000) && monitor.update(moving, 8000) == FenceLight::Neutral);
  assert(monitor.alertLevel() == 0);
  receive(moving, inside, 9000);
  receive(moving, inside, 10000);
  receive(moving, inside, 11000);
  receive(moving, smallError, 11000);
  assert(moving.trusted(11000) && monitor.update(moving, 11000) == FenceLight::Inside);
  receive(moving, "GNGGA,123456.00,4100.005,N,08700.000,W,1,04,3.5,0,M,0,M,,", 12000);
  assert(!moving.trusted(12000) && moving.hdop(12000) == 3.5 && monitor.update(moving, 12000) == FenceLight::Neutral);

  GpsStatus aroundCircle;
  FenceMonitor circle;
  circle.points[0] = {41.0000833333, -87};
  circle.radiusFeet = 26;
  receive(aroundCircle, inside, 1000);
  receive(aroundCircle, inside, 2000);
  receive(aroundCircle, inside, 3000);
  receive(aroundCircle, smallError, 3000);
  assert(circle.update(aroundCircle, 3000) == FenceLight::Inside);
  receive(aroundCircle, near, 4000);
  assert(circle.update(aroundCircle, 4000) == FenceLight::Near);
  receive(aroundCircle, outside, 5000);
  assert(circle.update(aroundCircle, 5000) == FenceLight::Near);
  receive(aroundCircle, outside, 6500);
  receive(aroundCircle, smallError, 6500);
  assert(circle.update(aroundCircle, 6500) == FenceLight::Near);
  receive(aroundCircle, outside, 8000);
  assert(circle.update(aroundCircle, 8000) == FenceLight::Outside);
  circle.keepOut = true;
  circle.reset();
  assert(circle.update(aroundCircle, 8000) == FenceLight::Near);
  assert(circle.update(aroundCircle, 13000) == FenceLight::Neutral);

  GpsStatus unpaired;
  receive(unpaired, smallError, 10);
  receive(unpaired, inside, 20);
  receive(unpaired, inside, 1020);
  receive(unpaired, inside, 2020);
  assert(std::abs(unpaired.horizontalErrorMeters(2020) - std::hypot(.2, .2)) < .0001);
  receive(unpaired, "GNGGA,123456.10,4100.005,N,08700.000,W,1,08,0.8,0,M,0,M,,", 2120);
  assert(unpaired.horizontalErrorMeters(2120) == -1 && unpaired.fenceMarginFeet(2120) == 20);
  assert(unpaired.estimatingAccuracy(2120) && !unpaired.estimatingAccuracy(2170));
  receive(unpaired, "GNGST,123456.10,0.6,,,,0.0,0.0,0.8", 2170);
  assert(unpaired.horizontalErrorMeters(2170) == -1);
}
