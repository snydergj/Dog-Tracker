#include "DogTrackerRadio.h"

#include <Preferences.h>
#include <RadioLib.h>
#include <SPI.h>
#include <atomic>
#include <esp_timer.h>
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
constexpr int kBeeperPin = 17;
constexpr int kMotorPin = 6;
constexpr unsigned kBeepsPerGroup = 3;
constexpr unsigned kBeepGroups = 4;
constexpr uint64_t kNormalBeepUs = 100000;
constexpr uint64_t kFastBeepUs = 60000;
constexpr uint64_t kBeepGroupGapUs = 240000;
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
uint64_t localId;
uint64_t peerId;
uint64_t highestNonce;
uint64_t lastSent;
uint64_t lastReading;
uint64_t sentReading;
uint32_t readingSample;
uint8_t queuedFence;
uint16_t queuedDistance;
float fenceFeet = NAN;
bool returnAllowed;
uint32_t fenceReceivedAt;
FenceState baseFenceState;
uint32_t radioAt;
uint32_t readingAt;
uint8_t outputs;
esp_timer_handle_t beeperTimer;
unsigned beeperEdges;
uint64_t beeperStepUs;
std::atomic<bool> beeperRunning{false};
esp_timer_handle_t motorTimer;
constexpr uint16_t kCommand = 2;
constexpr uint16_t kReply = 3;
struct __attribute__((packed)) Signal {
  uint16_t schema;
  uint8_t action;
  uint8_t result;
  uint32_t identifier;
  uint64_t readingNonce;
  uint64_t recipient;
  uint16_t reserved;
};
static_assert(sizeof(Signal) == sizeof(Reading));
Signal pending{};
uint32_t queuedAt;
bool waitingForReply;
bool pendingReturn;
struct __attribute__((packed)) FenceChunk {
  uint16_t schema;
  uint32_t transfer;
  uint16_t total;
  uint16_t offset;
  uint8_t bytes[16];
};
static_assert(sizeof(FenceChunk) == sizeof(Reading));
FenceChunk syncChunk{};
bool syncPending;
uint32_t syncQueuedAt;
uint8_t syncBuffer[768];
uint32_t syncTransfer;
uint16_t syncLength;
uint16_t syncTotal;
uint32_t syncAt;
FenceInstaller fenceInstaller;
constexpr const char *kResults[] = {"OK", "DISABLED", "BUSY", "EXPIRED", "PAUSED"};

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

bool transmitFrame(const void *frame) {
  if (!configured || sequence == 0xffffff) return false;
  uint8_t packet[kPacketBytes];
  for (size_t i = 0; i < 6; ++i) packet[i] = (localId >> ((5 - i) * 8)) & 0xff;
  write24(packet + 6, epoch);
  write24(packet + 9, ++sequence);
  if (mbedtls_gcm_crypt_and_tag(&cipher, MBEDTLS_GCM_ENCRYPT, sizeof(Reading), packet, kNonceBytes, nullptr, 0,
                               static_cast<const uint8_t *>(frame), packet + kNonceBytes, kTagBytes,
                               packet + kNonceBytes + sizeof(Reading))) return false;
  digitalWrite(kTransmitPath, HIGH);
  const bool sent = radio.transmit(packet, sizeof(packet)) == RADIOLIB_ERR_NONE;
  digitalWrite(kTransmitPath, LOW);
  radioAt = millis();
  listening = armReceiver();
  if (sent) lastSent = read48(packet + 6);
  return sent;
}

bool readFrame(uint8_t *frame, uint64_t &peer, uint64_t &nonce, float &rssi, float &snr) {
  if (!listening || !digitalRead(kIrq)) return false;
  uint8_t packet[kPacketBytes];
  const size_t length = radio.getPacketLength();
  const int16_t status = radio.readData(packet, sizeof(packet));
  rssi = radio.getRSSI();
  snr = radio.getSNR();
  listening = armReceiver();
  if (status != RADIOLIB_ERR_NONE || length != sizeof(packet)) return false;
  peer = read48(packet);
  nonce = read48(packet + 6);
  if (!peer || peer == localId || (peerId && peerId != peer) || nonce <= highestNonce) return false;
  return mbedtls_gcm_auth_decrypt(&cipher, sizeof(Reading), packet, kNonceBytes, nullptr, 0,
                                 packet + kNonceBytes + sizeof(Reading), kTagBytes,
                                 packet + kNonceBytes, frame) == 0;
}

void report(uint32_t identifier, unsigned result) {
  Serial.printf("LORA RESULT %lu %s\n", static_cast<unsigned long>(identifier), kResults[result]);
}

bool initOutput(int pin, esp_timer_handle_t &timer, esp_timer_cb_t callback, const char *name) {
  pinMode(pin, OUTPUT);
  digitalWrite(pin, LOW);
  esp_timer_create_args_t args{};
  args.callback = callback;
  args.name = name;
  return esp_timer_create(&args, &timer) == ESP_OK;
}

void stepBeeper(void *) {
  ++beeperEdges;
  constexpr unsigned edgesPerGroup = 2 * kBeepsPerGroup;
  const bool low = beeperEdges % 2 != 0;
  digitalWrite(kBeeperPin, low ? LOW : HIGH);
  if (beeperEdges == edgesPerGroup * kBeepGroups - 1) {
    beeperRunning = false;
    return;
  }
  const bool groupGap = beeperEdges % edgesPerGroup == edgesPerGroup - 1;
  if (esp_timer_start_once(beeperTimer, groupGap ? kBeepGroupGapUs : beeperStepUs) != ESP_OK) {
    digitalWrite(kBeeperPin, LOW);
    beeperRunning = false;
  }
}

bool startBeeper(bool fast = false) {
  if (beeperRunning.exchange(true)) return false;
  beeperEdges = 0;
  beeperStepUs = fast ? kFastBeepUs : kNormalBeepUs;
  digitalWrite(kBeeperPin, HIGH);
  if (esp_timer_start_once(beeperTimer, beeperStepUs) == ESP_OK) return true;
  digitalWrite(kBeeperPin, LOW);
  beeperRunning = false;
  return false;
}

void stopMotor(void *) { digitalWrite(kMotorPin, LOW); }
}

bool begin(bool receiver) {
  if (!prefs.begin("tracker-radio", false)) return false;
  if (!receiver) {
    outputs = prefs.getUChar("outputs", 0) & 3;
    if ((outputs & 1) && !initOutput(kBeeperPin, beeperTimer, stepBeeper, "collar-beeper")) outputs &= ~1;
    if ((outputs & 2) && !initOutput(kMotorPin, motorTimer, stopMotor, "collar-motor")) outputs &= ~2;
  }
  uint8_t key[kKeyBytes];
  if (prefs.getBytesLength("key") != sizeof(key) || prefs.getBytes("key", key, sizeof(key)) != sizeof(key)) {
    Serial.println("LORA UNPAIRED");
    return false;
  }
  mbedtls_gcm_init(&cipher);
  const int result = mbedtls_gcm_setkey(&cipher, MBEDTLS_CIPHER_ID_AES, key, 256);
  if (result) return false;
  // Reserve a new nonce range before sending telemetry, commands, or replies.
  epoch = prefs.getUInt("epoch") + 1;
  if (!epoch || epoch > 0xffffff || !prefs.putUInt("epoch", epoch)) {
    Serial.println("LORA ERROR nonce counter");
    return false;
  }
  const uint64_t mac = ESP.getEfuseMac();
  for (size_t i = 0; i < 6; ++i) localId = (localId << 8) | ((mac >> (i * 8)) & 0xff);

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

void setFenceInstaller(FenceInstaller installer) { fenceInstaller = installer; }

bool localCue(bool fast) {
  if (fast && (outputs & 2)) {
    if (esp_timer_start_once(motorTimer, 250000) != ESP_OK) return false;
    digitalWrite(kMotorPin, HIGH);
    return true;
  }
  return (outputs & 1) && startBeeper(fast);
}

bool send(const Reading &reading) { return transmitFrame(&reading); }

FenceState baseFence() {
  return millis() - fenceReceivedAt < 8000 ? baseFenceState : FenceState::Unknown;
}

float baseFenceFeet() { return baseFence() == FenceState::Unknown ? NAN : fenceFeet; }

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
  uint8_t frame[sizeof(Reading)];
  uint64_t peer, nonce;
  if (!readFrame(frame, peer, nonce, rssi, snr)) return false;
  memcpy(&reading, frame, sizeof(reading));
  if (reading.schema == 5) {
    FenceChunk reply;
    memcpy(&reply, frame, sizeof(reply));
    if (syncPending && reply.transfer == syncChunk.transfer && reply.offset == syncChunk.offset) {
      highestNonce = nonce;
      Serial.printf("LORA SYNC %lu %u %s\n", static_cast<unsigned long>(reply.transfer),
                    reply.offset, reply.total == 0 ? "OK" : "ERROR");
      syncPending = false;
    }
    return false;
  }
  if (reading.schema == kReply && waitingForReply) {
    Signal reply;
    memcpy(&reply, frame, sizeof(reply));
    if (reply.identifier == pending.identifier && reply.action == pending.action && reply.recipient == localId &&
        reply.readingNonce == pending.readingNonce && reply.result < 3) {
      highestNonce = nonce;
      report(reply.identifier, reply.result);
      pending = {};
      waitingForReply = false;
    }
    return false;
  }
  if (reading.schema != kSchema) return false;
  peerId = peer;
  highestNonce = nonce;
  lastReading = nonce;
  readingAt = millis();
  session = nonce >> 24;
  readingSample = reading.sample;
  queuedFence = 0;
  returnAllowed = false;
  return true;
}

void serviceSignals(bool receiver) {
  const uint32_t now = millis();
  if (!configured) return;
  if (receiver) {
    if (syncPending && now - syncQueuedAt > 20000) {
      Serial.printf("LORA SYNC %lu %u ERROR\n", static_cast<unsigned long>(syncChunk.transfer), syncChunk.offset);
      syncPending = false;
    }
    if (syncPending && !waitingForReply && lastReading && sentReading != lastReading &&
        now - readingAt >= 55 && now - readingAt < 850) {
      sentReading = lastReading;
      transmitFrame(&syncChunk);
      return;
    }
    if (pending.identifier && (now - queuedAt >= 5000 || (waitingForReply && now - radioAt >= 650))) {
      report(pending.identifier, 3);
      pending = {};
      waitingForReply = false;
    }
    const bool sendCue = pending.identifier && (!pendingReturn || returnAllowed);
    if (!waitingForReply && lastReading && sentReading != lastReading && (sendCue || queuedFence)) {
      const uint32_t elapsed = now - readingAt;
      if (elapsed >= 55 && elapsed < (queuedFence ? 850u : 180u)) {
        Signal frame = sendCue ? pending : Signal{};
        frame.schema = kCommand;
        frame.recipient = peerId;
        frame.readingNonce = lastReading;
        frame.reserved = queuedFence | (queuedDistance << 3);
        sentReading = lastReading;
        if (transmitFrame(&frame) && sendCue) {
          pending = frame;
          waitingForReply = true;
        }
      }
    }
    return;
  }

  if (now - radioAt >= 1000) {
    if (listening) radio.standby();
    listening = false;
    return;
  }
  uint8_t frame[sizeof(Reading)];
  uint64_t peer, nonce;
  float rssi, snr;
  if (!readFrame(frame, peer, nonce, rssi, snr)) return;
  uint16_t schema;
  memcpy(&schema, frame, sizeof(schema));
  if (schema == 4) {
    FenceChunk chunk;
    memcpy(&chunk, frame, sizeof(chunk));
    highestNonce = nonce;
    peerId = peer;
    bool accepted = false;
    if (chunk.total > 0 && chunk.total <= sizeof(syncBuffer) && chunk.offset < chunk.total && chunk.offset % 16 == 0) {
      if (chunk.offset == 0 && (chunk.transfer != syncTransfer || now - syncAt > 120000)) {
        syncTransfer = chunk.transfer;
        syncLength = 0;
        syncTotal = chunk.total;
        syncAt = now;
      }
      if (chunk.transfer == syncTransfer && chunk.total == syncTotal && now - syncAt <= 120000) {
        const uint16_t count = min(static_cast<uint16_t>(16), static_cast<uint16_t>(chunk.total - chunk.offset));
        if (chunk.offset == syncLength) {
          memcpy(syncBuffer + syncLength, chunk.bytes, count);
          syncLength += count;
          accepted = syncLength < syncTotal || (fenceInstaller && fenceInstaller(syncBuffer, syncTotal));
          if (!accepted) syncLength -= count;
        } else if (chunk.offset + count <= syncLength) {
          accepted = !memcmp(syncBuffer + chunk.offset, chunk.bytes, count);
        }
      }
      syncAt = now;
    }
    chunk.schema = 5;
    chunk.total = accepted ? 0 : 1;
    memset(chunk.bytes, 0, sizeof(chunk.bytes));
    delay(25);
    transmitFrame(&chunk);
    return;
  }
  Signal command;
  memcpy(&command, frame, sizeof(command));
  if (command.schema != kCommand || command.recipient != localId || command.readingNonce != lastSent ||
      (command.reserved & 7) > 4 || command.action > 2 ||
      (command.action ? !command.identifier : command.identifier || !command.reserved)) return;
  peerId = peer;
  highestNonce = nonce;
  if (command.reserved) {
    baseFenceState = static_cast<FenceState>((command.reserved & 7) - 1);
    const unsigned encoded = command.reserved >> 3;
    fenceFeet = encoded ? static_cast<float>(encoded) - 4096 : NAN;
    fenceReceivedAt = now;
  }
  if (!command.action) return;
  static uint32_t lastOutput;
  // Keep the original action in the reply so the base can match it.
  const uint8_t output = command.action == 2 && !(outputs & 2) ? 1 : command.action;
  command.result = 0;
  if (!(outputs & output)) command.result = 1;
  else if (lastOutput && now - lastOutput < 4000) command.result = 2;
  else {
    lastOutput = now;
    if (output == 1) {
      if (!startBeeper(command.action == 2)) command.result = 2;
    } else if (esp_timer_start_once(motorTimer, 250000) == ESP_OK) {
      digitalWrite(kMotorPin, HIGH);
    } else command.result = 2;
  }
  command.schema = kReply;
  command.recipient = peer;
  delay(25);  // Give the base time to switch from TX to RX.
  transmitFrame(&command);
}

bool loraOnly() {
  if (!prefs.getBool("wifi-once", false)) return true;
  prefs.remove("wifi-once");
  return false;
}

bool setLoraOnly(bool enabled) { return prefs.putBool("wifi-once", !enabled) != 0; }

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
      char action[8], tail;
      unsigned long identifier, session;
      long distance;
      unsigned total, offset;
      char hex[33];
      if (receiver && sscanf(command, "LORA SYNC %lu %u %u %32s %c", &identifier, &total, &offset, hex, &tail) == 4) {
        bool valid = identifier && total && total <= sizeof(syncBuffer) && offset < total && offset % 16 == 0 &&
                     strlen(hex) == 2 * min(16u, total - offset);
        FenceChunk next{};
        next.schema = 4; next.transfer = identifier; next.total = total; next.offset = offset;
        for (unsigned i = 0; valid && i < strlen(hex); ++i) {
          const char c = hex[i];
          const int digit = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
          if (digit < 0) valid = false;
          else next.bytes[i / 2] |= digit << (i % 2 ? 0 : 4);
        }
        if (valid && configured && !syncPending) {
          syncChunk = next; syncPending = true; syncQueuedAt = millis();
        } else Serial.printf("LORA SYNC %lu %u ERROR\n", identifier, offset);
      } else if (receiver && sscanf(command, "LORA SIGNAL %7s %lu %c", action, &identifier, &tail) == 2 &&
          identifier && identifier <= 0xffffff &&
          (!strcmp(action, "BEEP") || !strcmp(action, "VIBRATE") || !strcmp(action, "RETURN"))) {
        if (!configured || pending.identifier) report(identifier, 2);
        else {
          pending = {};
          pending.schema = kCommand;
          pending.action = !strcmp(action, "BEEP") ? 1 : 2;
          pendingReturn = !strcmp(action, "RETURN");
          pending.identifier = identifier;
          queuedAt = millis();
        }
      } else if (receiver &&
                 (sscanf(command, "LORA FENCE %lu %lu %7s %ld %c", &session, &identifier, action, &distance, &tail) == 4 ||
                  sscanf(command, "LORA FENCE %lu %lu %7s %c", &session, &identifier, action, &tail) == 3)) {
        const bool hasDistance = sscanf(command, "LORA FENCE %lu %lu %7s %ld %c",
                                       &session, &identifier, action, &distance, &tail) == 4;
        if (lastReading && session == (lastReading >> 24) && identifier == readingSample) {
          queuedDistance = hasDistance ? constrain(distance, -4095L, 4095L) + 4096 : 0;
          if (!strcmp(action, "UNKNOWN")) queuedFence = 1;
          else if (!strcmp(action, "INSIDE")) queuedFence = 2;
          else if (!strcmp(action, "NEAR")) queuedFence = 3;
          else if (!strcmp(action, "OUTSIDE") || !strcmp(action, "RETURN")) queuedFence = 4;
          returnAllowed = !strcmp(action, "RETURN");
          if (queuedFence && !returnAllowed && pendingReturn && pending.identifier && !waitingForReply) {
            report(pending.identifier, 4);
            pending = {};
          }
        }
      } else {
        bool saved = false;
        if (!strncmp(command, "LORA KEY ", 9)) saved = saveKey(command + 9);
        else if (!receiver && !strcmp(command, "LORA ONLY") && configured) saved = setLoraOnly(true);
        else if (!receiver && !strcmp(command, "LORA WIFI")) saved = setLoraOnly(false);
        else if (!receiver && sscanf(command, "LORA OUTPUTS %lu %c", &identifier, &tail) == 1 && identifier <= 3)
          saved = prefs.putUChar("outputs", identifier) != 0;
        Serial.println(saved ? "\nLORA SAVED; press RST" : "\nLORA ERROR settings");
      }
    }
    memset(command, 0, sizeof(command));
    length = 0;
    overflow = false;
  }
}
}  // namespace trackerRadio
