#include <Arduino.h>
#include <DogTrackerRadio.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>
#include <cJSON.h>
#include <esp_random.h>
#include <esp_system.h>
#include <string.h>

#include "DashboardAssets.h"
#include "GpsStatus.h"
#include "TrackerDisplay.h"
#include "Updater.h"
#include "Version.h"
#include "OfflineFence.h"

namespace {
constexpr int kGnssPower = 3;
constexpr int kGnssRx = 33;
constexpr int kGnssTx = 34;
constexpr int kUserButton = 0;
constexpr int kBatterySense = 1;
constexpr int kBatteryEnable = 2;
constexpr uint32_t kBatterySampleIntervalMs = 5000;
constexpr uint32_t kBatterySettleMs = 100;
constexpr unsigned long kBaud = 115200;
constexpr unsigned long kJoinTimeout = 25000;
constexpr unsigned long kPortalTimeout = 300000;
constexpr char kDashboardHost[] = "dogtracker";
constexpr char kDashboardDomain[] = "dogtracker.local";
constexpr char kDirectPasswordKey[] = "direct-pass";

struct Settings {
  char network[33];
  char password[65];
  char token[256];
};

Settings settings{};
Preferences storage;
WebServer portal(80);
GpsStatus gpsStatus;
FenceMonitor fenceMonitor;
FenceLight fenceLight = FenceLight::Neutral;
int batteryMillivolts = 0;
String fenceDocument = "{\"revision\":0,\"active\":-1,\"presets\":[]}";
uint32_t fenceRevision = 0;
bool connecting = false;
bool portalOpen = false;
bool directOpen = false;
bool dashboardOpen = false;
bool checkedForUpdate = false;
bool buttonHandled = false;
bool buttonPressed = false;
bool radioReady = false;
bool radioOnly = false;
unsigned long networkStarted;
unsigned long lastPortalNotice;
unsigned long lastDashboardNotice;
unsigned long buttonDown;
uint32_t displayAwakeAt = 0;
unsigned long restartAt;
char setupNetwork[24];
char setupPassword[17];
char formNonce[17];
char directNetwork[26];
char directPassword[13];

void printPortalNotice() {
  Serial.printf("SETUP Wi-Fi: %s | Password: %s | http://192.168.4.1/\n", setupNetwork, setupPassword);
  lastPortalNotice = millis();
}

void showForm() {
  String page = R"HTML(<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Jamboni Wi-Fi</title>
<style>body{font:1rem/1.5 system-ui;margin:3rem auto;padding:0 1rem;max-width:28rem;color:#162d26}label{display:block;margin-top:1rem}input,button{display:block;font:inherit;padding:.55rem;box-sizing:border-box;width:100%;margin-top:.25rem}button{background:#0d5c43;color:white;border:0;border-radius:.4rem;margin-top:1.25rem}p{color:#435c53}</style>
<h1>Jamboni Wi-Fi</h1><form method="post" action="/setup">
<label>2.4 GHz network name<input name="network" required maxlength="32" autocomplete="off"></label>
<label>Wi-Fi password<input name="password" type="password" maxlength="64" autocomplete="new-password"></label>
<label>GitHub update token (optional)<input name="token" type="password" maxlength="255" autocomplete="new-password"></label>
<p>For a private repository, use a fine-grained token with read-only Contents access to Dog-Tracker. Public releases can be checked without a token.</p><input type="hidden" name="nonce" value=")HTML";
  page += formNonce;
  page += "\"><button>Save and restart</button></form></html>";
  portal.sendHeader("Cache-Control", "no-store");
  portal.send(200, "text/html; charset=utf-8", page);
}

void saveForm() {
  if (!portalOpen || restartAt || portal.arg("nonce") != formNonce) {
    portal.send(403, "text/plain", "Reopen the setup page and try again.");
    return;
  }
  const String network = portal.arg("network");
  const String password = portal.arg("password");
  const String token = portal.arg("token");
  bool tokenValid = !token.length() || (token.startsWith("github_pat_") && token.length() > 11);
  for (size_t i = 0; tokenValid && i < token.length(); ++i) {
    const char character = token[i];
    tokenValid = isalnum(static_cast<unsigned char>(character)) || character == '_';
  }
  if (!network.length() || network.length() >= sizeof(settings.network) ||
      password.length() >= sizeof(settings.password) || (password.length() && password.length() < 8) ||
      token.length() >= sizeof(settings.token) || !tokenValid) {
    portal.send(400, "text/plain", "Check the network name, Wi-Fi password and fine-grained token.");
    return;
  }
  Settings next{};
  network.toCharArray(next.network, sizeof(next.network));
  password.toCharArray(next.password, sizeof(next.password));
  token.toCharArray(next.token, sizeof(next.token));
  if (storage.putBytes("settings", &next, sizeof(next)) != sizeof(next)) {
    portal.send(500, "text/plain", "Could not save the settings. Try again.");
    return;
  }
  portal.sendHeader("Cache-Control", "no-store");
  if (radioReady) trackerRadio::setLoraOnly(false);
  portal.send(200, "text/plain", "Settings saved. The tracker will restart and join the network.");
  restartAt = millis() + 1500;
}

bool allowDashboardRequest() {
  if (!dashboardOpen) {
    portal.send(404);
    return false;
  }
  // Reject DNS rebinding through unrelated names on the local network.
  const String host = portal.hostHeader();
  const String address = (directOpen ? WiFi.softAPIP() : WiFi.localIP()).toString();
  const bool namedHost = !directOpen && (host.equalsIgnoreCase(kDashboardDomain) || host.equalsIgnoreCase("dogtracker.local:80"));
  if (!namedHost && host != address && host != address + ":80") {
    portal.send(403);
    return false;
  }
  portal.sendHeader("Cache-Control", "no-store");
  portal.sendHeader("X-Content-Type-Options", "nosniff");
  return true;
}

void sendDashboardAsset(const char *type, const char *asset) {
  if (allowDashboardRequest()) portal.send_P(200, type, asset);
}

bool readFencePoint(const cJSON *point, Coordinates &coordinates) {
  const cJSON *lat = cJSON_GetArrayItem(point, 0);
  const cJSON *lon = cJSON_GetArrayItem(point, 1);
  if (!cJSON_IsArray(point) || cJSON_GetArraySize(point) != 2 || !cJSON_IsNumber(lat) || !cJSON_IsNumber(lon) ||
      fabs(lat->valuedouble) > 90 || fabs(lon->valuedouble) > 180) return false;
  coordinates = {lat->valuedouble, lon->valuedouble};
  return true;
}

bool readFenceDocument(const cJSON *document, FenceMonitor &monitor, uint32_t &revision) {
  const cJSON *rev = cJSON_GetObjectItemCaseSensitive(document, "revision");
  const cJSON *active = cJSON_GetObjectItemCaseSensitive(document, "active");
  const cJSON *presets = cJSON_GetObjectItemCaseSensitive(document, "presets");
  const cJSON *beeps = cJSON_GetObjectItemCaseSensitive(document, "collarBeeps");
  if (!cJSON_IsNumber(rev) || rev->valuedouble < 0 || rev->valuedouble > 1000000000 ||
      rev->valueint != rev->valuedouble || !cJSON_IsNumber(active) || active->valueint != active->valuedouble ||
      !cJSON_IsArray(presets) || (beeps && !cJSON_IsBool(beeps))) return false;
  const int count = cJSON_GetArraySize(presets);
  if (count > 6 || active->valueint < -1 || active->valueint >= count) return false;
  revision = rev->valueint;
  monitor.beepOnFence = cJSON_IsTrue(beeps);
  for (int i = 0; i < count; ++i) {
    const cJSON *preset = cJSON_GetArrayItem(presets, i);
    const cJSON *name = cJSON_GetObjectItemCaseSensitive(preset, "name");
    const cJSON *mode = cJSON_GetObjectItemCaseSensitive(preset, "mode");
    const cJSON *shape = cJSON_GetObjectItemCaseSensitive(preset, "shape");
    if (!cJSON_IsString(name) || !*name->valuestring || strlen(name->valuestring) > 120 ||
        !cJSON_IsString(mode) || (strcmp(mode->valuestring, "inside") && strcmp(mode->valuestring, "outside"))) return false;
    const bool selected = i == active->valueint;
    if (selected) monitor.keepOut = !strcmp(mode->valuestring, "outside");
    if (cJSON_IsString(shape) && !strcmp(shape->valuestring, "circle")) {
      Coordinates center;
      const cJSON *radius = cJSON_GetObjectItemCaseSensitive(preset, "radiusFeet");
      if (!cJSON_IsNumber(radius) || radius->valuedouble < 1 || radius->valuedouble > 100000 ||
          !readFencePoint(cJSON_GetObjectItemCaseSensitive(preset, "center"), center)) return false;
      if (selected) {
        monitor.points[0] = center;
        monitor.radiusFeet = radius->valuedouble;
      }
      continue;
    }
    const cJSON *points = cJSON_GetObjectItemCaseSensitive(preset, "points");
    if ((shape && (!cJSON_IsString(shape) || strcmp(shape->valuestring, "polygon"))) || !cJSON_IsArray(points)) return false;
    const int vertices = cJSON_GetArraySize(points);
    if (vertices < 3 || vertices > 40) return false;
    for (int j = 0; j < vertices; ++j) {
      Coordinates coordinates;
      if (!readFencePoint(cJSON_GetArrayItem(points, j), coordinates)) return false;
      if (selected) monitor.points[j] = coordinates;
    }
    if (selected) monitor.count = vertices;
  }
  return true;
}

void sendFences() {
  if (allowDashboardRequest()) portal.send(200, "application/json", fenceDocument);
}

void saveFences() {
  if (!allowDashboardRequest()) return;
  if (portal.header("X-Tracker-Fence") != "1") {
    portal.send(403);
    return;
  }
  String body = portal.arg("plain");
  if (body.length() > 9000) {
    portal.send(413);
    return;
  }
  cJSON *document = cJSON_ParseWithOpts(body.c_str(), nullptr, true);
  FenceMonitor next;
  uint32_t base;
  if (!readFenceDocument(document, next, base)) {
    cJSON_Delete(document);
    portal.send(400);
    return;
  }
  if (base != fenceRevision) {
    cJSON_Delete(document);
    portal.send(409, "application/json", fenceDocument);
    return;
  }
  cJSON_SetNumberValue(cJSON_GetObjectItemCaseSensitive(document, "revision"), base + 1);
  char *updated = cJSON_PrintUnformatted(document);
  cJSON_Delete(document);
  if (!updated || !storage.putString("fences", updated)) {
    cJSON_free(updated);
    portal.send(503);
    return;
  }
  fenceDocument = updated;
  cJSON_free(updated);
  fenceRevision = base + 1;
  fenceMonitor = next;
  fenceLight = FenceLight::Neutral;
  portal.send(200, "application/json", fenceDocument);
}

int secondsUtc(uint32_t now) {
  const time_t systemTime = time(nullptr);
  return systemTime >= 1700000000 ? static_cast<int>(systemTime % 86400) : gpsStatus.secondsUtc(now);
}

void sendDashboardStatus() {
  if (!allowDashboardRequest()) return;
  const uint32_t now = millis();
  cJSON *status = cJSON_CreateObject();
  const Coordinates position = gpsStatus.position();
  const bool trusted = gpsStatus.trusted(now);
  const bool accuracyPending = gpsStatus.estimatingAccuracy(now);
  char body[640];
  const bool ready = status && cJSON_AddStringToObject(status, "gga", gpsStatus.latestGga(now)) &&
      cJSON_AddBoolToObject(status, "trusted", trusted) &&
      cJSON_AddNumberToObject(status, "hdop", gpsStatus.hdop(now)) &&
      cJSON_AddNumberToObject(status, "sample", gpsStatus.sampleId()) &&
      cJSON_AddNumberToObject(status, "latitude", position.latitude) &&
      cJSON_AddNumberToObject(status, "longitude", position.longitude) &&
      cJSON_AddNumberToObject(status, "fenceRevision", fenceRevision) &&
      cJSON_AddBoolToObject(status, "fenceOutside", !accuracyPending && fenceLight == FenceLight::Outside) &&
      cJSON_AddNumberToObject(status, "horizontalErrorM", gpsStatus.horizontalErrorMeters(now)) &&
      cJSON_AddBoolToObject(status, "accuracyPending", accuracyPending) &&
      cJSON_AddNumberToObject(status, "utc", secondsUtc(now)) &&
      cJSON_AddNumberToObject(status, "chipC", temperatureRead()) &&
      cJSON_AddNumberToObject(status, "batteryMv", batteryMillivolts) &&
      cJSON_AddNumberToObject(status, "uptimeSeconds", now / 1000) &&
      cJSON_AddNumberToObject(status, "directClients", directOpen ? WiFi.softAPgetStationNum() : -1) &&
      cJSON_AddStringToObject(status, "version", TRACKER_VERSION) &&
      cJSON_PrintPreallocated(status, body, sizeof(body), false);
  cJSON_Delete(status);
  if (ready) portal.send(200, "application/json", body);
  else portal.send(503);
}

void printDashboardNotice() {
  Serial.printf("\nDashboard: http://%s/\n", WiFi.localIP().toString().c_str());
  lastDashboardNotice = millis();
}

void startPortal() {
  if (portalOpen) return;
  connecting = false;
  WiFi.disconnect();
  WiFi.mode(WIFI_AP);
  snprintf(setupNetwork, sizeof(setupNetwork), "DogTracker-%06X", static_cast<unsigned>(ESP.getEfuseMac() & 0xffffff));
  snprintf(setupPassword, sizeof(setupPassword), "%08X%08X", esp_random(), esp_random());
  snprintf(formNonce, sizeof(formNonce), "%08X%08X", esp_random(), esp_random());
  if (!WiFi.softAP(setupNetwork, setupPassword, 1, 0, 1)) {
    Serial.println("SETUP could not start. Hold USER to retry.");
    WiFi.mode(WIFI_OFF);
    return;
  }
  portal.begin();
  portalOpen = true;
  networkStarted = millis();
  printPortalNotice();
}

bool loadDirectPassword() {
  constexpr size_t length = sizeof(directPassword) - 1;
  if (storage.isKey(kDirectPasswordKey) &&
      storage.getBytes(kDirectPasswordKey, directPassword, length) == length &&
      strspn(directPassword, "0123456789ABCDEF") == length) return true;
  snprintf(directPassword, sizeof(directPassword), "%08X%04X", esp_random(), esp_random() & 0xffff);
  return storage.putBytes(kDirectPasswordKey, directPassword, length) == length;
}

bool startDirectWifi() {
  snprintf(directNetwork, sizeof(directNetwork), "DogTracker-Direct-%06X", static_cast<unsigned>(ESP.getEfuseMac() & 0xffffff));
  WiFi.mode(WIFI_AP);
  if (!loadDirectPassword()) {
    Serial.println("Direct Wi-Fi could not save its password.");
    WiFi.mode(WIFI_OFF);
    return false;
  }
  if (!WiFi.softAP(directNetwork, directPassword, 1, 0, 4)) {
    Serial.println("Direct Wi-Fi could not start.");
    WiFi.mode(WIFI_OFF);
    return false;
  }
  directOpen = dashboardOpen = true;
  connecting = false;
  portal.begin();
  Serial.println("Direct Wi-Fi dashboard at http://192.168.4.1/.");
  return true;
}

void startHomeWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(settings.network, settings.password);
  networkStarted = millis();
  connecting = true;
}

void updateTask(void *) {
  configTime(0, 0, "time.cloudflare.com", "pool.ntp.org");
  const unsigned long start = millis();
  while (time(nullptr) < 1700000000 && millis() - start < 20000) vTaskDelay(pdMS_TO_TICKS(250));
  if (time(nullptr) >= 1700000000) checkForTrackerUpdate(settings.token[0] ? settings.token : nullptr);
  else Serial.println("OTA skipped because the clock could not synchronize.");
  vTaskDelete(nullptr);
}

void serviceNetwork() {
  const unsigned long now = millis();
  if (directOpen) {
    portal.handleClient();
  } else if (portalOpen) {
    portal.handleClient();
    if (restartAt && static_cast<long>(now - restartAt) >= 0) ESP.restart();
    if (now - lastPortalNotice >= 10000) printPortalNotice();
    if (!restartAt && now - networkStarted >= kPortalTimeout) {
      portal.stop();
      WiFi.softAPdisconnect(true);
      WiFi.mode(WIFI_OFF);
      portalOpen = false;
      Serial.println("SETUP closed. Hold USER for three seconds to reopen it.");
    }
  } else if (WiFi.status() == WL_CONNECTED) {
    if (!dashboardOpen) {
      connecting = false;
      Serial.println("Wi-Fi connected.");
      portal.begin();
      dashboardOpen = true;
      if (MDNS.begin(kDashboardHost)) MDNS.addService("http", "tcp", 80);
      printDashboardNotice();
      if (!checkedForUpdate) {
        checkedForUpdate = true;
        if (xTaskCreate(updateTask, "OTA", 12288, nullptr, 1, nullptr) != pdPASS) {
          Serial.println("OTA could not start.");
        }
      }
    }
    portal.handleClient();
    if (millis() - lastDashboardNotice >= 15000) printDashboardNotice();
  } else if (dashboardOpen) {
    portal.stop();
    MDNS.end();
    dashboardOpen = false;
    networkStarted = now;
    connecting = true;
  } else if (connecting && now - networkStarted >= kJoinTimeout) {
    Serial.println("Home Wi-Fi unavailable. Starting Direct Wi-Fi.");
    if (!startDirectWifi()) startHomeWifi();
  }

  if (digitalRead(kUserButton) == HIGH) {
    if (buttonPressed && !buttonHandled && now - buttonDown < 1000) displayAwakeAt = now;
    const bool requestDirect = buttonPressed && !buttonHandled && now - buttonDown >= 1000 && now - buttonDown < 3000;
    buttonPressed = false;
    buttonDown = now;
    buttonHandled = false;
    if (requestDirect) {
      if (radioOnly) {
        storage.remove("direct");
        if (trackerRadio::setLoraOnly(false)) ESP.restart();
      } else if (storage.putBool("direct", !directOpen)) ESP.restart();
    }
  } else {
    buttonPressed = true;
    if (!buttonHandled && now - buttonDown >= 3000) {
      // Restart into setup. An incomplete download never becomes the active image.
      buttonHandled = true;
      if (!portalOpen && storage.putBool("setup", true)) ESP.restart();
    }
  }
}

void serviceBattery(uint32_t now) {
  static uint32_t switchedAt = now - kBatterySampleIntervalMs;
  static bool enabled = false;
  if (!enabled) {
    if (now - switchedAt < kBatterySampleIntervalMs) return;
    digitalWrite(kBatteryEnable, HIGH);
    switchedAt = now;
    enabled = true;
    return;
  }
  if (now - switchedAt < kBatterySettleMs) return;

  constexpr int samples = 8;
  uint32_t total = 0;
  for (int sample = 0; sample < samples; ++sample) total += analogReadMilliVolts(kBatterySense);
  digitalWrite(kBatteryEnable, LOW);
  switchedAt = now;
  enabled = false;

  // Heltec V2 divides VBAT by 4.9 before it reaches GPIO1.
  const int measured = (total * 49 + samples * 5) / (samples * 10);
  if (measured < 2800 || measured > 4350) batteryMillivolts = 0;
  else if (!batteryMillivolts) batteryMillivolts = measured;
  else batteryMillivolts = (batteryMillivolts * 3 + measured + 2) / 4;
}

void serviceRadio(uint32_t now) {
  trackerRadio::serviceUsb(false);
  if (!radioReady) return;
  static uint32_t sentAt = millis() - 3000;
  if (now - sentAt < 3000) return;
  // Allow GST to arrive before consuming this location report.
  if (gpsStatus.estimatingAccuracy(now)) return;
  sentAt = now;
  const bool hasFix = gpsStatus.hasFix(now);
  const bool trusted = gpsStatus.trusted(now);
  const Coordinates position = gpsStatus.position();
  const double error = gpsStatus.horizontalErrorMeters(now);
  const trackerRadio::Reading reading{
      trackerRadio::kSchema,
      static_cast<uint8_t>((hasFix ? trackerRadio::kHasFix : 0) | (trusted ? trackerRadio::kTrusted : 0) |
                           (offlineFence::installed ? 8 : 0)),
      static_cast<int8_t>(constrain(gpsStatus.satellites(now), -1, 127)),
      trusted ? static_cast<int32_t>(lround(position.latitude * 1e7)) : 0,
      trusted ? static_cast<int32_t>(lround(position.longitude * 1e7)) : 0,
      gpsStatus.sampleId(), secondsUtc(now),
      static_cast<uint16_t>(lround(constrain(gpsStatus.hdop(now), 0.0, 655.35) * 100)),
      error > 0 ? static_cast<uint16_t>(max(1L, lround(min(error, 655.35) * 100))) : static_cast<uint16_t>(0),
      static_cast<uint16_t>(batteryMillivolts)};
  if (!trackerRadio::send(reading)) Serial.println("\nLORA ERROR transmit");
}

void refreshDashboard(uint32_t now) {
  const bool awake = !radioOnly || now - displayAwakeAt < 60000;
  setTrackerDisplayAwake(awake);
  if (!awake) return;
  static uint32_t drawnAt = 0;
  if (now - drawnAt < 1000) return;
  drawnAt = now;

  DisplayNetwork network = DisplayNetwork::Offline;
  if (radioOnly) network = DisplayNetwork::LoRa;
  else if (portalOpen) network = DisplayNetwork::Setup;
  else if (connecting) network = DisplayNetwork::Joining;
  else if (WiFi.status() == WL_CONNECTED) network = DisplayNetwork::Connected;
  FenceLight indicator = FenceLight::Neutral;
  switch (trackerRadio::baseFence()) {
    case trackerRadio::FenceState::Inside: indicator = FenceLight::Inside; break;
    case trackerRadio::FenceState::Near: indicator = FenceLight::Near; break;
    case trackerRadio::FenceState::Outside: indicator = FenceLight::Outside; break;
    case trackerRadio::FenceState::Unknown: break;
  }
  const Dashboard status{secondsUtc(now), gpsStatus.satellites(now), gpsStatus.trusted(now),
                         temperatureRead(), network, offlineFence::installed ? offlineFence::light : indicator,
                         batteryMillivolts, offlineFence::installed ? offlineFence::feet : trackerRadio::baseFenceFeet()};
  if (directOpen) {
    static int lastClients = -1;
    const int clients = WiFi.softAPgetStationNum();
    if (clients != lastClients) {
      Serial.printf("\nDirect Wi-Fi clients: %d (uptime %lu s)\n", clients, static_cast<unsigned long>(now / 1000));
      lastClients = clients;
    }
    drawDirectWifi(status, directNetwork, directPassword, clients);
  } else drawTrackerDisplay(status);
}
}

void setup() {
  Serial.begin(kBaud);
#if ARDUINO_USB_CDC_ON_BOOT && ARDUINO_USB_MODE
  // A USB host can stop reading while the tracker is still serving Wi-Fi.
  Serial.setTxTimeoutMs(0);
#endif
  Serial.printf("Dog Tracker firmware %s\n", TRACKER_VERSION);
  Serial.printf("Reset reason: %d\n", static_cast<int>(esp_reset_reason()));
  pinMode(kGnssPower, OUTPUT);
  digitalWrite(kGnssPower, HIGH);
  pinMode(kBatteryEnable, OUTPUT);
  digitalWrite(kBatteryEnable, LOW);
  analogSetPinAttenuation(kBatterySense, ADC_2_5db);
  Serial1.setRxBufferSize(2048);
  Serial1.begin(kBaud, SERIAL_8N1, kGnssRx, kGnssTx);
  startTrackerDisplay();
  pinMode(kUserButton, INPUT_PULLUP);
  buttonDown = millis();

  storage.begin("dog-tracker", false);
  if (storage.isKey("fences")) {
    const String saved = storage.getString("fences");
    cJSON *document = cJSON_Parse(saved.c_str());
    FenceMonitor restored;
    if (readFenceDocument(document, restored, fenceRevision)) {
      fenceDocument = saved;
      fenceMonitor = restored;
    } else fenceRevision = 0;
    cJSON_Delete(document);
  }
  if (storage.getBytesLength("settings") == sizeof(settings)) storage.getBytes("settings", &settings, sizeof(settings));
  const bool forceSetup = storage.getBool("setup", false);
  const bool forceDirect = storage.getBool("direct", false);
  if (forceSetup) storage.remove("setup");
  if (forceDirect) storage.remove("direct");
  radioReady = trackerRadio::begin(false);
  offlineFence::begin();
  const bool preferRadio = radioReady && trackerRadio::loraOnly();
  radioOnly = preferRadio && !forceSetup && !forceDirect;
  portal.on("/", HTTP_GET, [] {
    if (portalOpen) showForm();
    else sendDashboardAsset("text/html; charset=utf-8", directOpen ? dashboard::kDirectIndex : dashboard::kIndex);
  });
  portal.on("/setup", HTTP_POST, saveForm);
  portal.on("/style.css", HTTP_GET, [] { sendDashboardAsset("text/css; charset=utf-8", dashboard::kStyle); });
  portal.on("/app.mjs", HTTP_GET, [] { sendDashboardAsset("text/javascript; charset=utf-8", dashboard::kApp); });
  portal.on("/gps.mjs", HTTP_GET, [] { sendDashboardAsset("text/javascript; charset=utf-8", dashboard::kGps); });
  portal.on("/geofence.mjs", HTTP_GET, [] { sendDashboardAsset("text/javascript; charset=utf-8", dashboard::kGeofence); });
  portal.on("/leaflet.js", HTTP_GET, [] { sendDashboardAsset("text/javascript; charset=utf-8", dashboard::kLeafletJs); });
  portal.on("/leaflet.css", HTTP_GET, [] { sendDashboardAsset("text/css; charset=utf-8", dashboard::kLeafletCss); });
  portal.on("/leaflet-license.txt", HTTP_GET, [] { sendDashboardAsset("text/plain; charset=utf-8", dashboard::kLeafletLicense); });
  portal.on("/api/status", HTTP_GET, sendDashboardStatus);
  const char *headers[] = {"X-Tracker-Fence"};
  portal.collectHeaders(headers, 1);
  portal.on("/api/fences", HTTP_GET, sendFences);
  portal.on("/api/fences", HTTP_POST, saveFences);
  WiFi.persistent(false);
  if (radioOnly) {
    WiFi.mode(WIFI_OFF);
    return;
  }
  if (!forceSetup && forceDirect && startDirectWifi()) return;
  if (forceSetup || !settings.network[0]) {
    startPortal();
  } else {
    startHomeWifi();
  }
}

void loop() {
  const uint32_t now = millis();
  // UC6580: enable GST at the navigation rate without saving receiver settings.
  static unsigned gstRequests = 0;
  if (gstRequests < 2 && now >= (gstRequests == 0 ? 2000u : 6000u)) {
    Serial1.println("$CFGMSG,0,7,1");
    ++gstRequests;
  }
  uint8_t output[256];
  size_t count = 0;
  while (count < sizeof(output) && Serial1.available()) {
    const uint8_t character = Serial1.read();
    output[count++] = character;
    gpsStatus.consume(static_cast<char>(character), now);
  }
  if (count) Serial.write(output, count);
  fenceLight = fenceMonitor.update(gpsStatus, now);
  offlineFence::update(gpsStatus, now);
  serviceBattery(now);
  serviceNetwork();
  serviceRadio(now);
  trackerRadio::serviceSignals(false);
  refreshDashboard(now);
  delay(1);
}
