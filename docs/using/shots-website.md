---
icon: lucide/lock-keyhole
---

# Your Shots Away from the Monitor

A private website with your past shots, for when the monitor is off or you are
somewhere else. It shows the same Session, Bag, Shots, Stats and Club screens as
the monitor, and only looks back: nothing on it can change a shot, a club or a
player, or shut anything down. Live shots still need
[the monitor's own page](phone.md) on its Wi-Fi.

![Session, Bag, Shots and More on the website, on a phone](images/shots-website.png)

It is off until you set it up. It runs in your own [Vercel](https://vercel.com)
account.

## How it works

1. The monitor sends its finished shot history shortly after it starts, and
   after a shot, a deletion, a correction or a change of players or their clubs. With no
   internet it waits and tries again; a shot never waits for it.
2. The website keeps one private file with the latest history: shots, player
   names, the clubs in their bags and practice results. Simulated and deleted shots are never sent.
3. A phone or computer that signed in once reads that file, and keeps the last
   copy so the shots open with no signal. It then says when they are from.

The numbers are the monitor's own, with its corrections, so both always agree.

## Sign a phone in

1. On the monitor, tap **More**, then **Phone**.
2. Scan the code under **Your phone**, on the same Wi-Fi. The phone becomes
   yours at home and goes on to the website, signed in.
3. Add the page to the home screen, as it then says.

![The sign-in page, the shots right after scanning, and Live at home on More](images/shots-website-sign-in.png)

There is nothing to type. **Live at home**, on the website's More, opens the
monitor's page again when you are on its Wi-Fi. A phone that is yours already
finds **Shots anywhere** on the monitor's More.

## Who can see it

- There are no accounts. A phone gets in with a **code from the monitor** or with
  the one long **sign-in key**, and then sees everyone's shots for a year.
- Only the owner's phone is given a code. It works once and ends after 5 minutes,
  so a photo of the monitor's screen is soon worth nothing. A friend's code never
  leads to the website.
- After that sign-in the address holds one more code, for the icon on the home
  screen: once, within 15 minutes. Do not share the page's address meanwhile.
- The key is for when the monitor is not there. Whoever has it gets in, so treat
  the sign-in link like a password. It is taken out of the address bar once
  opened, but your browser's history may still list it.
- The monitor has a different secret. It sends the shots and asks for codes, so
  whoever can read the Pi's files can also sign themselves in.
- Vercel holds only fingerprints (SHA-256) of both, never the secrets, and a
  small mark for each code that was used.
- Search engines are told to stay away, and other sites cannot show it in a frame.
- **Sign out**, in Settings, also deletes the copy kept on that device.

## Set it up

You need [Node.js](https://nodejs.org) 22 or newer, this repository, and the
website's address. Vercel shows it when you make the project.

1. **Make the project.** In Vercel, create a project and a **private** Blob
   store, and connect the store to the project. Connecting it adds what the
   functions need to open it.
2. **Make the sign-in key** on your computer:

    ```bash
    node shots-site/make-keys.mjs https://your-site.example
    ```

    It writes `sign-in-link.txt` and `environment.json` to `shots-site/secrets`,
    which git ignores, and shows neither.

3. **Link the monitor.** On the Pi:

    ```bash
    uv run python -m openflight.shots_site link --url https://your-site.example
    ```

    The secret stays in `~/.config/openflight/shots-site.json` on the Pi. The
    command prints only its fingerprint.

4. **Give Vercel three environment variables**, for Production:

    | Name | Value |
    |------|-------|
    | `SITE_KEY_SHA256` | from `environment.json` |
    | `COOKIE_SECRET` | from `environment.json` |
    | `UPLOAD_TOKEN_SHA256` | printed on the Pi |

    With any of them missing or wrong the website lets nobody in.

5. **Deploy.**

    ```bash
    (cd ui && npm ci)
    node shots-site/build.mjs
    npx vercel deploy --prod shots-site/deploy
    ```

    A change to an environment variable needs a new deploy too.

6. **Check it** on the Pi, then restart OpenFlight:

    ```bash
    uv run python -m openflight.shots_site check
    ```

7. **Scan the code** on the monitor, as above. Vercel's own login page appearing
   first means Deployment Protection covers the address: turn it off for
   Production, since the website has its own sign-in.

The website and the monitor need the same version for codes from the monitor.
After updating OpenFlight, repeat step 5.

## Put it on the home screen

Add it as you would [the monitor's page](phone.md#add-it-to-the-home-screen),
within 15 minutes of scanning; the icon is called **Shots**. An iPhone can keep
an icon's sign-in apart from the browser's, so the icon signs itself in the first
time. If it asks for a code, scan again, delete the icon and add it anew. An icon
that is not opened for a long time may lose its offline copy.

## Sign everybody out

Delete `shots-site/secrets`, make new keys, put the two new values in Vercel and
deploy. Every device then has to scan again, and deletes its kept copy when it
next connects.

To replace the monitor's secret, delete `~/.config/openflight/shots-site.json`
on the Pi and repeat steps 3 to 6. To stop sending, delete that file and
restart. The website keeps the last history until you delete it in Vercel.

## When the shots are old

Settings on the website says when they were last updated. That is the last time
something changed, not the last time the monitor was on. If it is too old, look
for `[SITE]` in the monitor's log, or run the check above.

## For developers

| Part | Where |
|------|-------|
| Sending | `src/openflight/shots_site.py` |
| Functions, build, headers, service worker | `shots-site/` |
| The app's website mode | `ui/src/site/` |
| Tests | `tests/test_shots_site.py`, `ui/tests/shotsSiteFunctions.test.ts`, `ui/src/site/`, and `npm run test:site` in `ui/` |
