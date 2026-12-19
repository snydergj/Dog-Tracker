#include <Arduino.h>
#include <DogTrackerRadio.h>

void setup() {
  Serial.begin(115200);
#if ARDUINO_USB_CDC_ON_BOOT && ARDUINO_USB_MODE
  Serial.setTxTimeoutMs(0);
#endif
  trackerRadio::begin(true);
}

void loop() {
  trackerRadio::serviceUsb(true);
  trackerRadio::Reading reading;
  uint32_t session;
  float rssi, snr;
  if (trackerRadio::receive(reading, session, rssi, snr)) {
    char line[320];
    snprintf(line, sizeof(line),
             "{\"protocol\":1,\"flags\":%u,\"satellites\":%d,\"latitudeE7\":%ld,\"longitudeE7\":%ld,"
             "\"session\":%lu,\"sample\":%lu,\"utc\":%ld,\"hdop100\":%u,\"errorCm\":%u,\"batteryMv\":%u,"
             "\"rssi\":%.1f,\"snr\":%.1f,\"fenceControl\":true,\"fenceDistance\":true,\"fenceSync\":true}\n",
             static_cast<unsigned>(reading.flags), static_cast<int>(reading.satellites),
             static_cast<long>(reading.latitudeE7), static_cast<long>(reading.longitudeE7),
             static_cast<unsigned long>(session), static_cast<unsigned long>(reading.sample), static_cast<long>(reading.utc),
             static_cast<unsigned>(reading.hdop100), static_cast<unsigned>(reading.errorCm),
             static_cast<unsigned>(reading.batteryMv), rssi, snr);
    Serial.print(line);
  }
  trackerRadio::serviceSignals(true);
  delay(2);
}
