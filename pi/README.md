# Dog Tracker on a Raspberry Pi 3 B+

The Pi serves the same touch dashboard locally and gets GPS and presets from the Heltec over Wi-Fi. Use the home network when you have it, or join the Heltec’s Direct Wi‑Fi network for a field test. The dashboard needs a compatible radio link before it can receive the Heltec’s position over LoRa.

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

If it is the Waveshare model, follow its documentation for antenna and jumper placement. Use `sudo raspi-config` to disable the serial login shell and enable the hardware serial port when you are ready for the UART bench test. Reboot, then check the GPIO serial device with `ls -l /dev/serial0`. Prefer that stable alias over guessing `/dev/ttyS0` or `/dev/ttyAMA0`. Start with a receive test using a known-compatible transmitter. The current tracker firmware sends its GPS over Wi-Fi and USB, so there is no LoRa GPS stream to receive yet. If the HAT uses the documented private protocol, a matching transmitter module or a raw-radio receiver will be needed before assuming the two radios can exchange positions.
