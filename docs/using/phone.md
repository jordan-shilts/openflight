---
icon: lucide/smartphone
---

# Use It on Your Phone

The touchscreen's screens also work in a phone browser, and the page can sit on
the home screen and open full screen like an app. Nothing comes from an app
store: the phone opens the same page the Pi already serves.

For the native companion apps over Bluetooth or the shot stream, see
[Phone app connection](../ios-ble.md) instead.

## Open it

1. Join the phone to the same Wi-Fi as the Pi.
2. On the touchscreen, tap **More**, then **Phone**.
3. Scan the code under **Your phone** with your own phone. A friend scans the
   one under **A friend's phone**.

![The Open on your phone screen: a code for your phone beside one for a friend's](images/phone-open-on-your-phone.png)

The address is also printed under each code, for example
`http://192.168.1.23:8080`, so it can be typed by hand. The code uses the Pi's
IP address because a `.local` name does not resolve on every network; the
`.local` name stands beside it as a second thing to try.

### With no home Wi-Fi

When the Pi is on [its own Wi-Fi](../setup/no-wifi.md), a code that joins the
phone to **OpenFlight** comes first; then scan yours or the friend's. The Wi-Fi
password is inside the first code. Only the monitor's own touchscreen is ever
given it; a phone or laptop that opens the same screen gets the address alone.

![Three codes side by side: Join the Wi-Fi, Your phone, A friend's phone](images/phone-join-the-monitors-wifi.png)

## Friends' phones

Anyone on the same Wi-Fi can scan the code, several at once. Every phone and the
touchscreen show the same shots, club and player.

| | Friends | Your phone and the touchscreen |
| --- | --- | --- |
| Follow every shot, watch replays | yes | yes |
| Pick the club and who is hitting, add a player | yes | yes |
| Save practice results | yes | yes |
| Clear or delete shots, take practice balls out | no | yes |
| Rename or remove players, change their bag of clubs | no | yes |
| Setup, settings, camera, upload, simulated shots | no | yes |
| Turn off the screen, shut down | no | yes |

The monitor itself refuses the rest, whatever the phone shows.

### Your own phone

The code under **Your phone** makes the phone yours. It works once, within 5
minutes; the screen then shows a new one. On a computer, type the address shown
under it.

With a [private website](shots-website.md) linked, the same scan goes on to it
and signs the phone in there too, so the shots open away from home as well. Add
that page to the home screen: its **More** has **Live at home** for the way back
to the monitor, and the monitor's **More** on your phone has **Shots anywhere**.
With no internet the phone is still yours at home; open **Shots anywhere** later.

Without a website, add the monitor's own page to the home screen.

- **Pair first, then add the icon.** An iPhone gives the icon a copy of what
  Safari knew when it was added. An icon that is older than the pairing stays a
  friend's: remove it and add it again.
- **Once per address.** The phone remembers it for the address it scanned, so
  pair again on another Wi-Fi, on the Pi's own Wi-Fi, or after the Pi gets a new
  IP address.
- **Forget all phones**, on the same screen, makes every paired phone a friend's
  again at once. It does not sign anybody out of the website; see
  [Sign everybody out](shots-website.md#sign-everybody-out).

## When the phone sleeps or walks away

- A phone that wakes, or comes back to the page, reconnects at once and picks
  up the shots hit meanwhile.
- With the monitor out of reach the open page keeps its shots and says **Not
  connected to the monitor**. Taps that would change something on the monitor
  do nothing then; they are not saved up for later.
- The first load is about 0.3 MB. After that the phone keeps the app's files
  and asks only whether there is a newer version.

## Add it to the home screen

=== "iPhone"

    1. Open the link in **Safari**.
    2. Tap **Share**, then **Add to Home Screen**, then **Add**.

    The OpenFlight icon then opens full screen, without Safari's bars.

=== "Android"

    1. Open the link in **Chrome**.
    2. Tap the **⋮** menu, then **Add to Home screen**.

## Hold it upright or sideways

Turn the phone and the screen follows: upright the tabs are along the bottom,
sideways along the left edge. Both work in the dark and the light theme.

![Live on a phone held upright: the carry, the ball's flight and five numbers](images/shot-screen-phone.png){ width="320" }

![Live on a phone held sideways, with the tabs along the left edge](images/shot-screen-phone-sideways.png)

- **Live** has the club at the top right and who is hitting beside it. The row
  below says when the monitor is ready, and what is wrong when it is not.
  **Picture** and **Data** switch between the flight and every number.
- **Practice**, **Bag** and **Session** work as on the touchscreen. Lists are as
  long as they need to be, so scroll them. Tap a ball to open it.
- **More** has Shots, Stats, Club, Players, Settings and Setup, with Camera and
  Debug under **Troubleshooting**. The arrow at the top left goes one page back.
  **Shut down** is the last row, and asks first.

## Let it say the result

A phone set down by the mat can read each shot out while its screen is on. Tap **More**, then
**Settings**, and turn on **Speak shots**. See
[Hear the result](shot-screen.md#hear-the-result).

## Limits

- **Same Wi-Fi only**, but no internet needed. The phone has to reach the Pi directly. It does not work
  over mobile data or from another network. For past shots elsewhere, see
  [Your shots away from the monitor](shots-website.md).
- **No offline mode.** The Pi serves plain HTTP, and browsers only allow
  service workers and offline storage over HTTPS. The icon opens nothing while
  the Pi is off or out of reach.
- **Android may add a shortcut, not an app.** Chrome only installs a page as an
  app over HTTPS. Over HTTP the home-screen icon can open as an ordinary
  browser tab, with the address bar showing.
- **No login.** Anyone on the Wi-Fi who opens the address can follow and pick the
  club and player; see [Friends' phones](#friends-phones). That keeps friends from
  clearing a session, not an attacker out: the page is plain HTTP, so someone
  listening on the network could copy your phone's pairing. Do not run
  OpenFlight on a network you do not trust.
- **The icon remembers one address.** If the router gives the Pi a new IP
  address the icon stops loading. Scan the code again, or reserve the Pi's
  address on the router.
- **One session, many screens.** Every phone and the touchscreen show the same
  shots, club and profile. Units, theme and language are set per device.

The **Open on your phone** button is hidden on a phone, since it is for the
kiosk.

## Related

- [TV Display Mode](display.md): a passive view for a TV or tablet
- [Running & modes](running.md#frequently-used-flags): changing the web port
