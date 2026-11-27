# jetwatch

A Telegram alert a few minutes **before** a private jet flies over you, so you can go outside and see it.

```
✈️ Gulfstream G650 · C-GXYZ
4,200 ft, descending, 210 kt - coming from the south-west
Closest at 14:24: 1.2 km to your north, about 70° above the horizon
Sky: scattered clouds - you should see it
Registered to: ...
[ Track it live ]
```

It is one module from **Zero**, the personal AI system I run at home (Telegram bot, local models, scheduled
automations, a pocket voice device). This part uses no AI model at all, just free public data and geometry.

## How it works

1. **Every 15 s** it asks two free, keyless ADS-B networks ([adsb.fi](https://adsb.fi), [adsb.lol](https://adsb.lol))
   for every aircraft within 25 nautical miles. If the first one fails, it asks the second. Your position is rounded
   to about 1 km before it leaves the machine.
2. **Is it a private jet?** It goes by the aircraft type code: Gulfstream, Global, Challenger, Citation, Falcon,
   Phenom, PC-24, HondaJet and the other business-jet families. Operators like NetJets and Flexjet are named.
3. **Will it pass over you?** Each jet's path is projected in a straight line, including its climb or descent, to
   the moment it is closest to you. You get an alert when that moment is under 4 minutes away and the jet will be
   at least 25° above the horizon (or within 3 km), below 18,000 ft.
4. **Can you see it?** It reads the nearest airport weather report (METAR). Broken or overcast cloud below the
   jet means no alert, except for the big ones (Global, G500 and up), which always get one.
5. **One alert per jet per pass.** The owner comes from adsbdb, and the alert has a live-tracking button.
6. **Location** is either a fixed home or your live Telegram location while you share it. It goes back to home when
   you stop sharing.

## Run it

```bash
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN=...   # optional; without it alerts print to the console
export TELEGRAM_CHAT_ID=...
python jetwatch.py --home 43.64 -79.39      # watch over a spot (saved for next time)
python jetwatch.py --test                   # sample alert from the nearest real jet in the air now
python jetwatch.py --status
```

In Zero the same module also answers Telegram commands: `/jets on|off|all|low|clouds on|clouds off|hours 7 22|home|test`
(see `command()`).

## Tests

```bash
pip install pytest && pytest -q
```

There are 21 tests, and none of them touch the network. They cover the path projection, elevation and lead-time
cut-offs, cloud hiding, the "always tell me" big jets, re-alert suppression, location rounding, failover between
the two networks, and live-location handling.

## Limits

- A business jet flying under a privacy address has no type, so it is missed. So is an airliner in private hands
  (a BBJ looks like any 737).
- The path is a straight line, so a jet that turns after the alert is a false alarm.
