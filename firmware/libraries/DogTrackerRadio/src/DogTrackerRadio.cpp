#include "DogTrackerRadio.h"

#include <Preferences.h>
#include <RadioLib.h>
#include <SPI.h>
#include <mbedtls/gcm.h>

namespace trackerRadio {
namespace {
constexpr int kFrontEndPower = 7;
constexpr int kFrontEndEnable = 4;
constexpr int kTransmitPath = 5;
constexpr int kChipSelect = 8;
constexpr int kIrq = 14;
constexpr int kReset = 12;
constexpr int kBusy = 13;
constexpr size_t kKeyBytes = 32;
constexpr size_t kNonceBytes = 12;
constexpr size_t kTagBytes = 16;
constexpr size_t kPacketBytes = kNonceBytes + sizeof(Reading) + kTagBytes;
SPIClass bus(FSPI);
Module module(kChipSelect, kIrq, kReset, kBusy, bus);
SX1262 radio(&module);
Preferences prefs;
mbedtls_gcm_context cipher;
bool configured;
bool listening;
uint32_t epoch;
uint32_t sequence;
uint64_t sender;
uint64_t highestNonce;

void write24(uint8_t *bytes, uint32_t value) {
  for (int i = 2; i >= 0; --i) {
    bytes[i] = value & 0xff;
    value >>= 8;
  }
}

uint64_t read48(const uint8_t *bytes) {
  uint64_t value = 0;
  for (int i = 0; i < 6; ++i) value = (value << 8) | bytes[i];
  return value;
}

int hexDigit(char character) {
  if (character >= '0' && character <= '9') return character - '0';
  if (character >= 'a' && character <= 'f') return character - 'a' + 10;
  if (character >= 'A' && character <= 'F') return character - 'A' + 10;
  return -1;
}

bool saveKey(const char *text) {
  if (strlen(text) != kKeyBytes * 2) return false;
  uint8_t key[kKeyBytes];
  for (size_t i = 0; i < sizeof(key); ++i) {
    const int high = hexDigit(text[i * 2]);
    const int low = hexDigit(text[i * 2 + 1]);
    if (high < 0 || low < 0) return false;
    key[i] = static_cast<uint8_t>(high * 16 + low);
  }
  return prefs.putBytes("key", key, sizeof(key)) == sizeof(key);
}

bool armReceiver() {
  if (radio.startReceive() == RADIOLIB_ERR_NONE) return true;
  Serial.println("LORA ERROR receive");
  return false;
}
}

bool begin(bool receiver) {
  if (!prefs.begin("tracker-radio", false)) return false;
  uint8_t key[kKeyBytes];
  if (prefs.getBytesLength("key") != sizeof(key) || prefs.getBytes("key", key, sizeof(key)) != sizeof(key)) {
    Serial.println("LORA UNPAIRED");
    return false;
  }
  mbedtls_gcm_init(&cipher);
  const int result = mbedtls_gcm_setkey(&cipher, MBEDTLS_CIPHER_ID_AES, key, 256);
  if (result) return false;
  if (!receiver) {
    // Reserve a new nonce range in flash before transmitting under the stored key.
    epoch = prefs.getUInt("epoch") + 1;
    if (!epoch || epoch > 0xffffff || !prefs.putUInt("epoch", epoch)) {
      Serial.println("LORA ERROR nonce counter");
      return false;
    }
    sender = ESP.getEfuseMac();
  }

  pinMode(kFrontEndPower, OUTPUT);
  pinMode(kFrontEndEnable, OUTPUT);
  pinMode(kTransmitPath, OUTPUT);
  digitalWrite(kFrontEndPower, HIGH);
  digitalWrite(kFrontEndEnable, HIGH);
  digitalWrite(kTransmitPath, receiver ? LOW : HIGH);
  bus.begin(9, 11, 10, kChipSelect);
  int16_t status = radio.begin(915.0, 500.0, 7, 5, RADIOLIB_SX126X_SYNC_WORD_PRIVATE, 0, 8, 1.8);
  if (status == RADIOLIB_ERR_NONE) status = radio.setDio2AsRfSwitch(true);
  if (status != RADIOLIB_ERR_NONE) {
    Serial.printf("LORA ERROR radio init %d\n", status);
    digitalWrite(kFrontEndEnable, LOW);
    digitalWrite(kFrontEndPower, LOW);
    return false;
  }
  listening = receiver && armReceiver();
  configured = true;
  Serial.println(receiver ? "LORA RECEIVER STARTED" : "LORA COLLAR READY");
  return true;
}

bool send(const Reading &reading) {
  if (!configured || sequence == 0xffffff) return false;
  uint8_t packet[kPacketBytes];
  for (size_t i = 0; i < 6; ++i) packet[i] = (sender >> (i * 8)) & 0xff;
  write24(packet + 6, epoch);
  write24(packet + 9, ++sequence);
  if (mbedtls_gcm_crypt_and_tag(&cipher, MBEDTLS_GCM_ENCRYPT, sizeof(reading), packet, kNonceBytes, nullptr, 0,
                               reinterpret_cast<const uint8_t *>(&reading), packet + kNonceBytes, kTagBytes,
                               packet + kNonceBytes + sizeof(reading))) return false;
  return radio.transmit(packet, sizeof(packet)) == RADIOLIB_ERR_NONE;
}

bool receive(Reading &reading, uint32_t &session, float &rssi, float &snr) {
  if (!configured) return false;
  if (!listening) {
    static uint32_t retriedAt;
    if (millis() - retriedAt >= 1000) {
      retriedAt = millis();
      listening = armReceiver();
    }
    return false;
  }
  if (!digitalRead(kIrq)) return false;
  uint8_t packet[kPacketBytes];
  const size_t length = radio.getPacketLength();
  const int16_t status = radio.readData(packet, sizeof(packet));
  rssi = radio.getRSSI();
  snr = radio.getSNR();
  listening = armReceiver();
  if (status != RADIOLIB_ERR_NONE || length != sizeof(packet)) return false;
  const uint64_t peer = read48(packet);
  const uint64_t nonce = read48(packet + 6);
  if ((sender && sender != peer) || nonce <= highestNonce ||
      mbedtls_gcm_auth_decrypt(&cipher, sizeof(reading), packet, kNonceBytes, nullptr, 0,
                               packet + kNonceBytes + sizeof(reading), kTagBytes, packet + kNonceBytes,
                               reinterpret_cast<uint8_t *>(&reading)) || reading.schema != kSchema) return false;
  sender = peer;
  highestNonce = nonce;
  session = nonce >> 24;
  return true;
}

bool loraOnly() { return prefs.getBool("only", false); }

bool setLoraOnly(bool enabled) { return prefs.putBool("only", enabled) != 0; }

void serviceUsb(bool receiver) {
  static char command[80];
  static size_t length;
  static bool overflow;
  for (int i = 0; i < 96 && Serial.available(); ++i) {
    const char character = Serial.read();
    if (character == '\r') continue;
    if (character != '\n') {
      if (length + 1 < sizeof(command)) command[length++] = character;
      else overflow = true;
      continue;
    }
    command[length] = 0;
    if (!overflow && !strncmp(command, "LORA ", 5)) {
      bool saved = false;
      if (!strncmp(command, "LORA KEY ", 9)) saved = saveKey(command + 9);
      else if (!receiver && !strcmp(command, "LORA ONLY") && configured) saved = setLoraOnly(true);
      else if (!receiver && !strcmp(command, "LORA WIFI")) saved = setLoraOnly(false);
      Serial.println(saved ? "\nLORA SAVED; press RST" : "\nLORA ERROR settings");
    }
    memset(command, 0, sizeof(command));
    length = 0;
    overflow = false;
  }
}
}  // namespace trackerRadio
