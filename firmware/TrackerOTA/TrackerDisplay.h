#pragma once

#include "FenceMonitor.h"

enum class DisplayNetwork { Offline, Joining, Connected, Setup, LoRa };

struct Dashboard {
  int utcSeconds;
  int satellites;
  bool gpsFix;
  float chipCelsius;
  DisplayNetwork network;
  FenceLight fence;
  int batteryMillivolts;
  float fenceFeet;
};

void startTrackerDisplay();
void setTrackerDisplayAwake(bool awake);
void drawTrackerDisplay(const Dashboard &dashboard);
void drawDirectWifi(const Dashboard &dashboard, const char *name, const char *password, int clients);
