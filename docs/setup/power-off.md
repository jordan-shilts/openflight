# Turning the Monitor Off

The footer power icon and **Menu → Shut down** open *Turn off the monitor?*.
**Turn off** stops the swing recorder (so its last clip and `radar.jsonl` line
are on the card), stops OpenFlight's own hardware, syncs the card and powers
the Pi off. Unplug only after the light next to the Pi 5's power button turns
from green to red; a clean power-off takes about 5 seconds on the Pi.

It refuses while a swing is still being measured: wait for **Ready**.

Only this monitor's own screen and the phone page (opened from its QR code)
can turn it off. `POST /api/shutdown` needs `{"target": "system"}` to power
off (with no target it closes the app only), and it answers 403 to a request
from any other web page (its `Origin` or `Host` is not this monitor).

## One-time setup on the Pi

Many Pis need nothing here: Raspberry Pi OS often lets its first user run
`sudo` without a password. As the user the kiosk service runs as, check it
without powering anything off:

```bash
sudo -n -l /usr/bin/systemctl poweroff && echo "power-off allowed"
```

If it says "power-off allowed", skip the rest of this section.

The OpenFlight service runs outside any login session, so the Pi does not let
it power off on its own. Allow the three commands it needs (stop the recorder, start it
again if a power-off is refused, power off):

```bash
cd ~/openflight
sed "s/OPENFLIGHT_USER/$(id -un)/" scripts/power/openflight-poweroff.sudoers > /tmp/085_openflight-poweroff
sudo install -m 0440 -o root -g root /tmp/085_openflight-poweroff /etc/sudoers.d/085_openflight-poweroff
sudo visudo -cf /etc/sudoers.d/085_openflight-poweroff
```

Run it as the user the kiosk service runs as: the file names that user.

Without it the dialog says the monitor is not set up to turn itself off and
offers **Close app** instead.

## Where it closes the app only

Started by hand (`openflight-server`, `npm run dev`) or on a Mac, Shut down
closes the app and the computer stays on. Force either behaviour with
`OPENFLIGHT_SHUTDOWN_MODE=app` or `OPENFLIGHT_SHUTDOWN_MODE=system`.

## The Pi's own power button

On Raspberry Pi OS with the desktop, one press of the Pi 5's button opens a
shutdown/reboot/logout window and a **second press** shuts down cleanly.
Holding the button cuts power without a clean shutdown. The v3 shell's
documented rear openings are Ethernet, the DC jack and a button hole wired to
a UPS HAT; none of them is for the Pi's own button or LED, so check your build
before telling anyone to press it.
