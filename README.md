# Jamboni

Firmware **v1.0.18** turns the collar backlight off after one minute in LoRa mode and stops refreshing the display while dark. Briefly press and release **USER** to wake the display for another minute. GPS reception, LoRa updates and collar alerts continue. Wi-Fi setup screens stay lit. Battery-runtime improvement has not yet been measured on the hardware.

## USB web installer

Open [Jamboni firmware](https://snydergj.github.io/Dog-Tracker/) in desktop Chrome or Edge, connect one Heltec Wireless Tracker V2 by USB, and choose **Collar** or **USB base**. Leave **Erase device** unchecked to preserve existing Jamboni pairing and Wi-Fi settings. These settings stay with each physical board when swapping roles. Fresh or erased boards need pairing. Close any dashboard using the USB port before installing.

The web installer is published from verified GitHub release images. The flasher workflow refreshes it after successful firmware workflows. GitHub Pages must use **GitHub Actions** as its publishing source.

A local browser app for checking a Heltec Wireless Tracker V2 over USB. It shows the latest position, recent trail and serial output. The demo uses a sample route. Position data stays in browser memory.

Use **Street** or **Satellite** in the top-right corner of the map. Satellite view uses [USGS National Map aerial imagery](https://www.usgs.gov/faqs/what-are-base-map-services-or-urls-used-national-map) for U.S. coverage. The tracker pin, trail and geofence work in either view. OpenStreetMap and USGS receive tile requests for the area being viewed when their respective layer is active.

## Wi-Fi setup and automatic updates

`firmware/TrackerOTA` is the Wi-Fi and OTA firmware. It still streams GPS to the USB map. A one-time USB install is needed to switch from `TrackerBench` to `TrackerOTA` and install the 8 MB layout with two app slots. In Arduino IDE, use **ESP32S3 Dev Module**, **Flash Size → 8MB**, **Partition Scheme → 8M with spiffs (3MB APP/1.5MB SPIFFS)**, **USB Mode → Hardware CDC and JTAG**, and **USB CDC On Boot → Enabled**. The GitHub Actions USB image is a merged flash image for address `0x0`. The smaller OTA image is for the updater.

The onboard dashboard shows UTC time, GPS fix status, satellites used, Wi-Fi status, and the firmware version. `CHIP C` is the ESP32-S3's internal temperature in Celsius. For an Arduino IDE build, first run `node firmware/embed-dashboard.mjs` from the repository root to embed the current web app. Install **Adafruit ST7735 and ST7789 Library**, **Adafruit GFX Library**, and **Adafruit BusIO**. The workflow pins the tested versions and embeds the web app automatically.

Since **v1.0.11**, the top-right battery icon is visible on the tracker screen in both Wi-Fi modes. The bars estimate charge from the voltage of the connected 3.7 V lithium battery. Amber signals low charge, red signals very low charge, and a gray dash indicates no valid voltage reading. USB charging can affect the estimate, so check the level while running on battery.

1. Connect USB and look for **Set up tracker Wi-Fi** on the map. It shows the tracker-specific network name and its randomly generated password. A separate serial monitor at 115200 baud can also read the `SETUP Wi-Fi` line. The setup network closes after five minutes. To reopen it, hold **USER** for three seconds while the tracker is running.
2. Join that temporary network from a phone or computer and open `http://192.168.4.1/`. Enter a **2.4 GHz** Wi-Fi network name and password. The tracker saves them and restarts.
3. Leave the GitHub token blank for public releases. If the [Dog-Tracker repository](https://github.com/snydergj/Dog-Tracker) is private, generate a [fine-grained GitHub token](https://github.com/settings/personal-access-tokens/new) restricted to that repository with **Contents: Read-only** and enter it directly into setup. The device stores its settings in local flash. Revoke the token if the tracker is lost, and reprovision it when the token expires.

GitHub Actions builds the firmware for changes to `main`, pull requests, and version tags. To publish a device update, increment `TRACKER_VERSION` in `firmware/TrackerOTA/Version.h`. Push the matching tag or push to `main` with the exact commit message `Release firmware v<version>` (for example, `Release firmware v1.0.1`). Routine commits build without publishing. On boot, the tracker checks for a newer release after Wi-Fi and clock sync. It downloads via HTTPS, compares the file's SHA-256 with GitHub's release metadata, and activates the other app slot after verifying the complete image. Keep the tracker powered through the update. Updates only need Wi-Fi at boot, and the GPS-to-map bench connection still uses USB.

## Open the tracker dashboard on a phone

With firmware **v1.0.3** or later, put the phone and the Heltec on the same trusted Wi-Fi network. Open [http://dogtracker.local/](http://dogtracker.local/) in the phone browser. If that name does not resolve, connect USB to the desktop app and look under **Connection** for the numeric dashboard address. The serial monitor also prints `Dashboard: http://…/` every 15 seconds while Wi-Fi is connected.

The Heltec serves the dashboard directly and reports live GPS, UTC time, satellite count, chip temperature and firmware version. Street and satellite tiles still need internet access on the phone. The trail is recorded while the page is open, and the geofence is saved in that browser. The dashboard uses local HTTP and is accessible to devices on the same network. Keep it off the public internet.

### Connect to the Heltec without a router

Hold **USER** for about one second and release before three seconds. The tracker restarts into **DIRECT WI-FI** and shows its network name, password, satellites used and connected-device count. Join that network on your phone, choose to stay connected if the phone reports no internet, and open [http://192.168.4.1/](http://192.168.4.1/) in the regular browser.

The tracker saves its Direct Wi-Fi password and remembers manually selected Direct Wi-Fi mode across power cycles. Since **v1.0.12**, it also starts Direct Wi-Fi automatically after 25 seconds if it cannot join or reconnect to saved home Wi-Fi. The onboard Direct Wi-Fi screen shows the network name and saved password. During this automatic fallback, the tracker stays in Direct Wi-Fi for the rest of the session so a connected phone can keep using the dashboard. The next boot tries home Wi-Fi again.

Hold **USER** for about one second while in Direct Wi-Fi to retry your saved home Wi-Fi and check for firmware updates. Holding **USER** for three seconds opens Wi-Fi setup. When debugging a drop, check the client count and dashboard uptime. Uptime that restarts from zero indicates a device reboot. The USB serial log reports the reset reason and changes in Direct Wi-Fi client count.

The direct connection defaults to the **Offline** map. It draws the GPS pin, trail and fence without internet. Street and satellite imagery need internet. Since v1.0.6, the tracker shares its saved presets across home Wi-Fi and the direct connection.

## Start the app

From this folder, run `node server.mjs` and open [Dog Tracker](http://127.0.0.1:8787) in desktop Chrome or Edge. Keep the terminal running. The server uses Node.js and has no packages to install. Internet access is needed for Leaflet and the basemap. **Try demo** runs without a board.

## Test the factory firmware

1. With the board powered off, attach the matching LoRa antenna to its U.FL connector. Connect the tracker with a USB-C data cable. On this PC, Windows identified the tracker as **USB Serial Device (COM6)**. The port number can change after reconnecting or flashing.
2. Close any serial monitor. Click **Connect USB** in the app and choose the tracker. It listens at **115200 baud**.
3. If the screen shows the Heltec factory LoRa test, hold **USER** for about one second and release. Heltec's factory example enters GPS test after a long press. Look for `gps_test`, `gps_detected`, or `LAT:` and `LON:` in **Serial output**. Button behavior depends on the installed firmware. If double-pressing **USER** opens the Heltec F&T function menu, tap **USER** to highlight **GPS** and hold it to select the function.
4. Keep the board powered outdoors and point the screen toward open sky. Allow several minutes for the first fix. Keep USB connected to see the fix in the browser. If the board already has a fix on its own screen, reconnect USB to check whether the firmware streams it. The factory serial format may omit satellite counts and repeat its last coordinates after losing its fix. The optional NMEA sketch reports explicit fix validity and satellite counts when present.

If the port is missing, check Device Manager under **Ports (COM & LPT)** and try another data cable or USB port. A boot log or LoRa messages confirm that USB is working. If the display has coordinates and USB still only sends LoRa messages, use the GPS-only sketch below to stream positions. The map reads Heltec factory `LAT: ..., LON: ...` lines and standard checksummed GGA/RMC NMEA. Meshtastic and MeshCore use different serial protocols.

## Optional GPS-only firmware

Use `firmware/TrackerBench/TrackerBench.ino` if the shipped firmware cannot stream coordinates. Uploading replaces the running firmware. Save it first if you need to restore it. The sketch starts the onboard GNSS and sends NMEA over USB. It does not drive the display or transmit LoRa.

1. In Arduino IDE, install **esp32 by Espressif Systems** in Boards Manager. Select **ESP32S3 Dev Module** and the tracker's current USB port.
2. Set **Flash Size → 8MB**, **PSRAM → Disabled**, **USB CDC On Boot → Enabled**, **USB Mode → Hardware CDC and JTAG**, and **Upload Mode → UART0 / Hardware CDC** if shown.
3. Disconnect the browser from USB before uploading the sketch. If upload cannot connect, hold **USER/BOOT**, tap **RESET**, release **USER/BOOT**, then select the newly listed USB port and retry.
4. After upload, tap **RESET** if needed, then reopen the port in the app. Raw `$GNGGA` or `$GNRMC` sentences can arrive before a valid position.

The factory flash backup for this tracker is in `.tracker-backups/`. To restore it, close the app's USB connection and use Espressif esptool with `--chip esp32s3 --port COM6 write-flash 0x0 <backup.bin>`, substituting the current port and full backup path.

## Test a LoRa link next

For a standalone field test, use a second compatible LoRa node as the receiver. Match the radio band for both boards and use the region setting for your location. One route is the **Heltec Wireless Tracker V2** Meshtastic target on the tracker and a compatible Meshtastic node connected to your phone or PC. Test a position packet across the room, then move the tracker outdoors and increase distance gradually. This app currently uses USB, so bringing LoRa positions into it requires a receiver integration.

For a Raspberry Pi base station, record the exact LoRa HAT model, radio chip, band, and whether its interface is SPI or UART. The Pi radio code will depend on those details. A compatible receiver will supply positions to this map and the touchscreen can show the latest fix and its age.

Use the [Raspberry Pi setup guide](pi/README.md) to set up the 7-inch touchscreen and launch the standalone dashboard over Wi-Fi or through the USB-connected Heltec LoRa base station. To build either Heltec sketch locally, install RadioLib 7.4.0 and add `firmware/libraries/DogTrackerRadio` to the Arduino libraries. Arduino CLI accepts it via `--library firmware/libraries/DogTrackerRadio`.

## Draw a geofence

1. Zoom the map to the property and choose **Draw fence**.
2. Name the preset and choose **Stay inside** for a perimeter or **Keep out** for an area such as a lawn being sprayed. Tap at least three corners in boundary order, or walk to each corner and tap **Add current position**. Choose **Save fence**. The Heltec dashboard stores up to six presets on the device. Use **Active preset** to choose which one to monitor, or select **Off**.
3. Keep the app open with a live GPS source to get browser alerts. It shows the estimated distance to the closest boundary and highlights approaching within 20, 10 and 5 feet. The tracker confirms a crossing after at least three reliable samples across three seconds. Weak or stale readings and sudden jumps pause the geofence until three consistent readings arrive. The board indicator is green on the permitted side, yellow within 20 feet or while confirming a crossing, red after confirmation, and gray without a reliable fix or active preset.
4. Tap **Enable alerts** for phone tones. Select **Voice** for spoken warnings if an English voice is installed, and **Vibration** if your browser offers it. Keep the dashboard visible and the phone unlocked. GPS can drift by more than five feet, so use these distances as estimates during the field test.

**Try demo** can check the outline against the example route. Its results are labeled as simulated. The fence is an on-screen alert and physical containment is still needed.

For a circle, choose **Shape → Circle**, tap the map or use the current GPS fix as the center, and enter a **Radius (ft)**. Circle presets use the same alerts and tracker display indicator as polygons.

The Heltec dashboard shows the satellites used, GPS quality, and horizontal dilution of precision (HDOP). HDOP is a satellite-geometry score. Walls, trees and reflected signals can still cause positional error even when the score is low. The USB desktop app keeps its presets in that browser. To move an older desktop fence onto the Heltec, use **Transfer fences → Show copyable code** on the USB dashboard and **Import pasted code** on the Heltec dashboard.

Since **v1.0.10**, the tracker uses the GNSS receiver's GST message to show estimated horizontal RMS error in feet. The outer edge of the shaded area is the fence alert margin, set to twice the estimated RMS error with a 5 ft minimum. When the receiver has no estimate for the current fix, the app shows no shaded area and uses a 20 ft fallback margin. Proximity alerts use the distance from the margin to the fence line. An outside alert still requires three reliable fixes over at least three seconds with the margin fully beyond the boundary. The shaded area conveys uncertainty rather than a calibrated probability, and reflected signals can still bias the position.

- [Heltec Wireless Tracker V2 docs](https://wiki.heltec.org/docs/devices/open-source-hardware/esp32-series/lora-32/wireless-tracker-v2/)
- [Heltec GNSS reception troubleshooting](https://heltec.org/project/wireless-tracker-v2/#faq)
- [Heltec V2 factory test source](https://github.com/HelTecAutomation/Heltec_ESP32/blob/master/examples/Factory_Test/Wireless_Tracker_V2_FactoryTest/Wireless_Tracker_V2_FactoryTest.ino)
- [Heltec F&T button and menu guide](https://wiki.heltec.org/docs/platform/f%26t/qs/)
- [Espressif USB CDC setup](https://docs.espressif.com/projects/arduino-esp32/en/latest/tutorials/cdc_dfu_flash.html)
- [Meshtastic Heltec hardware and flashing](https://meshtastic.org/docs/hardware/devices/heltec-automation/lora32/?heltec=tracker-v2)
