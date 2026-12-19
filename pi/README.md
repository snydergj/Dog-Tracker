# Jamboni on a Raspberry Pi 3 B+

With v1.0.19 on both Heltecs, **Fences → Update collar** transfers the active main fence, extra keep-out zone, collar-alert setting and marked base position over LoRa. Saving a changed scheme offers this transfer. Keep both boards powered and nearby until **Collar confirmed fences saved for offline use** appears. Interrupted transfers leave the collar's previous saved scheme active. After confirmation, the collar evaluates its own GPS and runs warnings independently of the Pi, including after a reboot. Send another update when changing fences or the collar-alert setting. Turning the Pi off does not disable saved collar alerts.

While drawing, **Undo last point** and **Name / Save** appear on the map. Leaving through Back to map, Connection, or Exit asks whether to save or discard an unfinished drawing. The touch keyboard appears inside the app window to avoid window-manager input grabs over VNC.

Tap the collar name at the top left to rename the current collar (up to 24 characters). The name is saved on this Pi across restarts. This labels the current connection; support for multiple simultaneous collars is still pending.

Tap a fence name or radius entry to open Jamboni's touch keyboard. **Done** applies the entry and **Cancel** keeps the old value. A physical keyboard also works in the entry dialog.

The Pi serves the touch dashboard locally. It can read GPS from a USB-connected Heltec LoRa base station or connect directly to the collar over Wi-Fi.

## LoRa bench setup with two Wireless Tracker V2 boards

Use a pair of **915 MHz Heltec Wireless Tracker V2** boards. Connect each 915 MHz LoRa antenna with the board powered off, before running radio firmware. The collar gets the `TrackerOTA` firmware. The second board gets the separate `TrackerBase` firmware and plugs directly into the Pi with a USB data cable. Match the images to the boards before flashing.

GitHub Actions builds both images in the `heltec-wireless-tracker-v2` workflow artifact. For an initial USB install, `heltec-wireless-tracker-v2-usb.bin` is the collar image and `heltec-wireless-tracker-v2-base-usb.bin` is the base image. Both are merged images for address `0x0`. Back up the existing flash before writing a merged image to a configured board. To keep existing settings, update the collar over Wi-Fi and use the base app image for the USB base station. The collar sends status about every three seconds, then briefly listens for commands from the base.

1. On the Pi, install `python3-serial` with `sudo apt install python3-serial`. Plug in one Heltec at a time and run `ls -l /dev/serial/by-id/` to find its path. The device may also appear as `/dev/ttyACM0`. If the Pi reports a permission error, run `sudo usermod -aG dialout "$USER"`, then log out and back in.
2. From the cloned repository, run `python3 pi/pair.py /dev/ttyACM0` on the collar. Press **RST** after it acknowledges the save. The script creates the pairing key in `~/.dog-tracker-lora-key` on the Pi. Keep that file private. If you erase the collar’s entire flash, generate a fresh key by using a new key-file path and pairing both boards again.
3. Repeat the same command and reset on the base using its actual serial device. Pairing both from the same Pi account uses the same key.
4. Leave the base plugged in and run `python3 pi/dashboard.py --serial /dev/ttyACM0 --kiosk`, substituting the base’s path. Prefer its `/dev/serial/by-id/` path once you know it. The dashboard shows signal strength and battery voltage when packets arrive. After the collar acquires a reliable GPS fix outdoors, verify that the marker appears. If no fresh packets arrive for ten seconds, the dashboard marks the link disconnected and pauses geofence evaluation.
5. From v1.0.16, a paired collar starts in LoRa mode. Hold **USER** for about one second and release to reboot into Wi-Fi for maintenance or OTA. A normal restart returns it to LoRa. Hold **USER** for three seconds to edit the saved Wi-Fi setup.

In USB LoRa mode, the Pi dashboard starts on the Offline map and stores fence presets in its browser. It uses the collar’s GPS uncertainty for local fence alerts. Presets created on the collar’s Wi-Fi dashboard live on the collar. An internet connection on the Pi enables its Street and Satellite layers. A Google Maps key is not required for the bench test.

### Full-screen touchscreen dashboard

Stop any running Dog Tracker server with **Ctrl+C** in its Terminal, then close Chromium windows so the next launch starts in kiosk mode. With the USB base plugged in, run the following from `~/Dog-Tracker`, using the base station's serial path.

```bash
python3 pi/dashboard.py --serial /dev/ttyACM0 --kiosk
```

The map fills the screen below a thin toolbar. Tap **Center map** to find the latest fix and **Details** to open connection, GPS and fence controls. Tap **Close details** to give the map the full width again. Use **Alt+F4** to close the dashboard window and **Ctrl+C** in Terminal to stop the server.

### Native Python dashboard preview

Stop the browser dashboard with **Ctrl+C** in its Terminal to free the USB port. From `~/Dog-Tracker` on the Pi, install the GUI packages and start the native preview.

```bash
sudo apt install python3-tk python3-serial python3-pil.imagetk
python3 pi/native.py --serial /dev/ttyACM0
```

Use the base station’s actual serial device if it differs. With no `--serial` option, one connected Heltec is selected automatically. Use **Connection** to choose a port or diagnose a missing or busy device.

#### Desktop shortcut

From the Pi’s Terminal, run this once to add **Jamboni** to the desktop and the **Accessories** menu.

```bash
cd ~/Dog-Tracker
git pull --ff-only
python3 pi/shortcut.py
```

Close any running dashboard, then choose **Raspberry menu → Accessories → Jamboni**. An older shortcut may still be labeled **Dog Tracker** on its first launch after updating. If you use the desktop icon and the Pi asks what to do with it, choose **Execute**. The **Open** option shows the shortcut in Mousepad.

The launcher updates the checkout with a fast-forward pull, opens the native app fullscreen and detects the USB base station. If the update fails or times out, it opens the installed copy. The last update log is at `~/.local/state/dog-tracker/launch.log` unless you set `XDG_STATE_HOME`.

You can also run the launcher from a Terminal on the Pi desktop.

```bash
python3 ~/Dog-Tracker/pi/shortcut.py --launch
```

The map opens on an offline grid. **Satellite** loads USGS aerial imagery when the Pi has internet. Drag to pan, pinch to zoom on a physical touchscreen that sends XInput2 touch events, or use **−** and **+**. Tap **Center** to resume following the collar. **Trail off** hides the breadcrumbs and pauses recording. Turning it back on shows earlier segments and starts a new segment at the next fix. **Clear trail** removes all recorded breadcrumbs and keeps the current trail setting and collar pin. Use **Exit** to quit or **Esc** to leave fullscreen.

Tap **Blank** in the top bar to cover the screen with black while location tracking, fence alerts and phone sharing continue. Tap the screen or press any key to restore the dashboard. The display backlight stays powered.

The top bar shows GPS fix, satellite count, LoRa signal strength, and signal-to-noise ratio. Tap any reading to see its units, GPS accuracy, and collar battery voltage. A narrow window shows a single **Stats** button.

Tap **Fence** to name a new polygon or circle. Choose **Stay inside** or **Keep out**. Tap the map to add polygon corners or set a circle’s center and enter its radius in feet. Tap **Save** to add it to the preset list. Saving with an existing name replaces that preset. **Main fence off** disables the primary boundary. Presets are stored on the Pi across restarts. **Alerts on** plays a local Pi sound at the 20, 10, and 5 ft approach thresholds and on a confirmed crossing. The Pi needs two distinct reliable fixes beyond the GPS uncertainty margin, at least two seconds apart, to confirm a crossing. Attach speakers to the Pi or use HDMI audio to hear local alerts.

With v1.0.16 on both Heltecs, the Pi evaluates its active fences and sends the result over LoRa. The collar shows green when clear, yellow near the boundary or while confirming a crossing, and red after a confirmed crossing. A hollow gray dot means there is no fresh verdict. The Pi must remain running and within LoRa range. The collar Wi-Fi dashboard's saved presets are for preview.

**Fence → Collar beeps** is on when Jamboni starts. Approach warnings use the normal beep. Confirmed crossings use the motor or the faster buzzer rhythm on a buzzer-only collar, repeating about every six seconds while stalled outside. In **Connection**, place the collar beside the base and tap **Mark base here** to save the return point. The fast cue pauses when reliable fixes show progress toward that point and resumes if progress stops for about ten seconds. Until a base point is saved, Jamboni looks for progress toward the fence boundary. Weak GPS and uncertain crossings pause outside cues.

An approach beep requires movement toward the boundary and at least two seconds of near-boundary fixes. Reported horizontal error above 4 m pauses fence warnings. Tap any telemetry chip (or **Stats** on a narrow display) to see the last automatic cue Jamboni queued, its time and its fence. The map's confirmation appears separately when the collar responds.

To create a keep-out area inside the property, leave the main **Stay inside** fence selected. Tap **Fence → New**, enter a different name, tap the rule to choose **Keep out**, and draw a polygon or circle. Tap **Save**. It becomes the extra keep-out zone while the main fence stays active. The two fence buttons open touch-friendly lists of saved fences. Use **Extra keep-out** to choose a zone or turn it off. The map shows the main boundary in green and the keep-out zone in orange. Both boundaries can raise alerts.

The map shows the active fence’s saved rule. To change just the rule, open **Fence**, select the preset, tap **Stay inside** or **Keep out** to switch it, and tap **Save**.

#### Phone screen and manual collar signals

To share the dashboard, tap **Connection → Start phone sharing** or add `--phone` to the launch command. For QR setup, install `python3-qrcode` with `sudo apt install python3-qrcode`, then tap **Show QR** and scan with your phone camera on the same trusted home Wi-Fi. **Copy link** is also available. Each new sharing session creates a new link. The phone displays the live map, trail, fence, and **Beep** and **Vibrate** buttons.

Manual collar signals require the collar and USB base firmware from [v1.0.13](https://github.com/snydergj/Dog-Tracker/releases/tag/v1.0.13) or later. GPS tracking also works on older builds, so a moving pin can appear even when beep commands time out. Update the collar over home Wi-Fi. To preserve the base's pairing key, write only its app image to the existing base firmware slot. For the project's standard base install, the base app starts at `0x10000` in the merged base image and boots from `0x10000` on the board. Check the boot slot if the board has a different flash history. Close the Pi dashboard before using its serial port for flashing.

The two outputs default to off. After confirming the components and installing suitable 3.3 V logic-compatible drivers, connect the collar by USB and use `python3 pi/pair.py /dev/ttyACM0 --outputs buzzer` to enable the active buzzer, `--outputs motor` for vibration or `--outputs both` for both. Substitute the collar's serial path and press **RST** after the acknowledgement. From v1.0.15, **Beep** and automatic fence alerts play four groups of three 100 ms pulses on **GPIO17**. **Vibrate** uses **GPIO6** for the motor when enabled. On a buzzer-only collar, **Vibrate** plays the same grouping with shorter 60 ms pulses. Use a current-rated supply and driver for the buzzer and a motor driver with flyback protection for a brushed motor. Enable the outputs and test them on the bench first. The app labels an acknowledgement from the collar. Verify the actual sound or vibration during the bench test.

## 1. Prepare the Pi and display

1. Open [Raspberry Pi Imager](https://www.raspberrypi.com/software/). Choose **Raspberry Pi 3**, then **Raspberry Pi OS (64-bit)** with the desktop. The Pi 3 B+ has 1 GB RAM, so start with the regular desktop edition and keep Chromium to a single dashboard tab. Choose the microSD card you intend to erase.
2. In Imager, set a hostname such as `dogtracker-pi`, a username and password, Wi-Fi, your country and time zone. Enable SSH only if you want to manage the Pi from another device on your network.
3. With power disconnected, connect the touchscreen. The official 7-inch display uses DSI. Follow the instructions for your exact [Touch Display](https://www.raspberrypi.com/documentation/accessories/display.html) or [Touch Display 2](https://www.raspberrypi.com/documentation/accessories/touch-display-2.html), including its power connection. For an aftermarket HDMI touchscreen, follow its instructions for HDMI video and the separate USB touch connection, if required.
4. Insert the card and boot. Confirm that touch and display rotation work before adding the HAT. For the Pi 3 B+, use a dependable micro-USB power supply. If mounting the HAT beside a DSI display, check standoff, ribbon-cable and power-connector clearance before applying power.

## 2. Run the dashboard

Open Terminal on the Pi and run:

```bash
sudo apt update
sudo apt install git python3 chromium
git clone https://github.com/snydergj/Dog-Tracker.git ~/Dog-Tracker
cd ~/Dog-Tracker
python3 pi/dashboard.py --kiosk
```

The program opens the local dashboard in Chromium. If `dogtracker.local` does not resolve, pass the Heltec’s current numeric IP. For example:

```bash
python3 pi/dashboard.py --tracker 192.168.1.51 --kiosk
```

For a field test, enable **DIRECT WI-FI** on the Heltec, then use the Pi’s network menu to join the tracker’s network using the password on the board. Stop the first dashboard process with **Ctrl+C**, then run:

```bash
python3 pi/dashboard.py --tracker 192.168.4.1 --kiosk
```

This starts on the Offline map. The GPS pin, trail, circle editor, and presets work over the direct connection. Background aerial and street imagery require internet. The browser talks to `127.0.0.1:8787` and the Pi program relays tracker data to and from the configured Heltec. On the Pi, omit `--kiosk` to test in a normal browser window at [http://127.0.0.1:8787/](http://127.0.0.1:8787/). Use **Alt+F4** to exit the full-screen browser.

Once manual launch works, you can add the following line at the end of `~/.config/labwc/autostart` on the current Raspberry Pi OS desktop to start it on login. Create the directory with `mkdir -p ~/.config/labwc` if needed, and substitute the `--tracker` argument you tested.

```bash
python3 "$HOME/Dog-Tracker/pi/dashboard.py" --tracker dogtracker.local --kiosk &
```

See the [official Raspberry Pi kiosk guide](https://www.raspberrypi.com/tutorials/how-to-use-a-raspberry-pi-in-kiosk-mode/) for desktop login and troubleshooting.

## 3. Identify and test the LoRa HAT

The listing resembles the [Waveshare SX1262 915M LoRa HAT](https://www.waveshare.com/wiki/SX1262_915M_LoRa_HAT). Check the exact model and revision on the board or packaging first. Waveshare documents a private over-the-air protocol for that UART HAT. The same chip and 915 MHz band alone do not confirm compatibility with the Heltec’s built-in radio.

If it is the Waveshare model, follow its documentation for antenna and jumper placement. Use `sudo raspi-config` to disable the serial login shell and enable the hardware serial port when you are ready for the UART bench test. Reboot, then check the GPIO serial device with `ls -l /dev/serial0`. Prefer that stable alias over guessing `/dev/ttyS0` or `/dev/ttyAMA0`. The USB base station described above uses the same radio and firmware protocol as the collar and can be installed without the HAT.

The **Fences** page contains the saved main fence and extra keep-out selection, drawing controls, and **Delete saved fence** with confirmation. Choose Polygon or Circle to draw on the map, then return to Fences to name and save it. **Back to map** closes the page. Firmware v1.0.17 on both Heltecs supports boundary distance in feet and a larger colored fence status on the collar in LoRa mode. Distance is to the boundary controlling the current warning and is limited to 4095 feet. Update both boards together.
