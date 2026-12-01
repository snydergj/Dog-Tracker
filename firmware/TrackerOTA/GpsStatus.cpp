#include "GpsStatus.h"

#include <string.h>
#include <math.h>
#include <stdlib.h>

namespace {
bool digit(char character) {
  return character >= '0' && character <= '9';
}

int hexDigit(char character) {
  if (digit(character)) return character - '0';
  if (character >= 'A' && character <= 'F') return character - 'A' + 10;
  if (character >= 'a' && character <= 'f') return character - 'a' + 10;
  return -1;
}

int smallNumber(const char *value) {
  int number = 0;
  if (!*value) return -1;
  for (; *value; ++value) {
    if (!digit(*value) || number > 9) return -1;
    number = number * 10 + *value - '0';
  }
  return number;
}

int parseTime(const char *value) {
  for (int i = 0; i < 6; ++i) if (!digit(value[i])) return -1;
  if (value[6] && value[6] != '.') return -1;
  const int hour = (value[0] - '0') * 10 + value[1] - '0';
  const int minute = (value[2] - '0') * 10 + value[3] - '0';
  const int second = (value[4] - '0') * 10 + value[5] - '0';
  return hour < 24 && minute < 60 && second < 60 ? hour * 3600 + minute * 60 + second : -1;
}

int fixEpoch(const char *value) {
  const int seconds = parseTime(value);
  if (seconds < 0 || !value[6]) return seconds < 0 ? -1 : seconds * 1000;
  int millis = 0;
  int scale = 100;
  if (!value[7]) return -1;
  for (const char *digitText = value + 7; *digitText; ++digitText) {
    if (!digit(*digitText)) return -1;
    millis += (*digitText - '0') * scale;
    scale /= 10;
  }
  return seconds * 1000 + millis;
}

double positiveNumber(const char *field) {
  char *end;
  const double value = strtod(field, &end);
  return end != field && !*end && isfinite(value) && value >= 0 ? value : -1;
}

double coordinate(const char *field, const char *direction, bool latitude) {
  const double value = positiveNumber(field);
  if (value < 0 || !*direction || direction[1] || !strchr(latitude ? "NS" : "EW", *direction)) return NAN;
  const double degrees = floor(value / 100);
  const double minutes = value - degrees * 100;
  const double result = degrees + minutes / 60;
  if (minutes >= 60 || result > (latitude ? 90 : 180)) return NAN;
  return *direction == 'S' || *direction == 'W' ? -result : result;
}

bool plausible(Coordinates a, Coordinates b, uint32_t elapsed) {
  constexpr double kRadians = 0.017453292519943295;
  const double east = remainder(b.longitude - a.longitude, 360) * cos(a.latitude * kRadians);
  const double meters = hypot(b.latitude - a.latitude, east) * 111195.08;
  return meters <= fmax(12, 5 + elapsed * .009);
}
}

void GpsStatus::consume(char character, uint32_t now) {
  if (character == '$') {
    sentence_[0] = character;
    length_ = 1;
  } else if (length_) {
    if (character == '\r' || character == '\n') {
      sentence_[length_] = '\0';
      parse(now);
      length_ = 0;
    } else if (length_ < sizeof(sentence_) - 1 && character >= ' ' && character <= '~') {
      sentence_[length_++] = character;
    } else {
      length_ = 0;
    }
  }
}

void GpsStatus::parse(uint32_t now) {
  if (length_ < 10) return;
  const bool accuracy = strncmp(sentence_ + 3, "GST,", 4) == 0;
  if (!accuracy && strncmp(sentence_ + 3, "GGA,", 4) != 0) return;
  char *checksum = strchr(sentence_ + 7, '*');
  if (!checksum || strlen(checksum) != 3) return;
  const int high = hexDigit(checksum[1]);
  const int low = hexDigit(checksum[2]);
  if (high < 0 || low < 0) return;
  unsigned parity = 0;
  for (const char *letter = sentence_ + 1; letter < checksum; ++letter) parity ^= *letter;
  if (parity != static_cast<unsigned>(high * 16 + low)) return;

  char fieldsBuffer[128];
  const size_t payloadLength = checksum - (sentence_ + 7);
  memcpy(fieldsBuffer, sentence_ + 7, payloadLength);
  fieldsBuffer[payloadLength] = '\0';
  char *fields[8];
  fields[0] = fieldsBuffer;
  for (unsigned index = 1; index < 8; ++index) {
    char *comma = strchr(fields[index - 1], ',');
    if (!comma) return;
    *comma = '\0';
    fields[index] = comma + 1;
  }
  if (char *comma = strchr(fields[7], ',')) *comma = '\0';
  if (accuracy) {
    const double latError = positiveNumber(fields[5]);
    const double lonError = positiveNumber(fields[6]);
    errorEpoch_ = fixEpoch(fields[0]);
    errorAt_ = now;
    horizontalError_ = latError >= 0 && lonError >= 0 && latError <= 10000 && lonError <= 10000 &&
        (latError > 0 || lonError > 0) ? hypot(latError, lonError) : -1;
    return;
  }
  const int quality = smallNumber(fields[5]);
  const int count = smallNumber(fields[6]);
  if (quality < 0 || count < 0) return;
  fix_ = quality > 0;
  satellites_ = count;
  hdop_ = positiveNumber(fields[7]);
  const uint32_t interval = now - fixReceivedAt_;
  if (sampleId_ && interval > 0) accuracyWaitMs_ = interval < 600 ? interval / 2 : 300;
  fixReceivedAt_ = now;
  fixEpoch_ = fixEpoch(fields[0]);
  ++sampleId_;
  const Coordinates point{coordinate(fields[1], fields[2], true), coordinate(fields[3], fields[4], false)};
  if (fix_ && count >= 5 && hdop_ > 0 && hdop_ <= 2.5 && isfinite(point.latitude) && isfinite(point.longitude)) {
    updatePosition(point, now);
  } else {
    trusted_ = false;
    candidateCount_ = 0;
  }
  memcpy(latestGga_, sentence_, length_ + 1);
  const int gpsTime = parseTime(fields[0]);
  if (fix_ && gpsTime >= 0) {
    clockSeconds_ = gpsTime;
    clockReceivedAt_ = now;
  }
}

void GpsStatus::updatePosition(Coordinates point, uint32_t now) {
  if (trusted_ && hasPosition_ && now - positionAt_ < 5000 && plausible(position_, point, now - positionAt_)) {
    position_ = point;
    positionAt_ = now;
    return;
  }
  trusted_ = false;
  if (!candidateCount_ || now - candidateAt_ >= 5000 || !plausible(candidate_, point, now - candidateAt_)) {
    candidateCount_ = 0;
  }
  candidate_ = point;
  candidateAt_ = now;
  if (++candidateCount_ < 3) return;
  position_ = point;
  positionAt_ = now;
  hasPosition_ = trusted_ = true;
  candidateCount_ = 0;
}

bool GpsStatus::current(uint32_t now) const {
  return satellites_ >= 0 && now - fixReceivedAt_ < 5000;
}

int GpsStatus::satellites(uint32_t now) const {
  return current(now) ? satellites_ : -1;
}

bool GpsStatus::hasFix(uint32_t now) const {
  return current(now) && fix_;
}

double GpsStatus::hdop(uint32_t now) const {
  return current(now) ? hdop_ : -1;
}

double GpsStatus::horizontalErrorMeters(uint32_t now) const {
  return trusted(now) && fixEpoch_ >= 0 && fixEpoch_ == errorEpoch_ && now - errorAt_ < 5000 ? horizontalError_ : -1;
}

double GpsStatus::fenceMarginFeet(uint32_t now) const {
  const double estimate = horizontalErrorMeters(now);
  return estimate > 0 ? fmax(5, 2 * estimate / 0.3048) : 20;
}

bool GpsStatus::estimatingAccuracy(uint32_t now) const {
  return trusted(now) && now - fixReceivedAt_ < accuracyWaitMs_ && horizontalErrorMeters(now) < 0;
}

bool GpsStatus::trusted(uint32_t now) const {
  return current(now) && trusted_;
}

const char *GpsStatus::latestGga(uint32_t now) const {
  return current(now) ? latestGga_ : "";
}

int GpsStatus::secondsUtc(uint32_t now) const {
  const uint32_t elapsed = now - clockReceivedAt_;
  if (clockSeconds_ < 0 || elapsed >= 86400000) return -1;
  return (clockSeconds_ + elapsed / 1000) % 86400;
}
