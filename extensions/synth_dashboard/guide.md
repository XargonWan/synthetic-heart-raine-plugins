# Dashboard

A card for every extension installed on this SyntH, and one for the Core: what each
provides, whether it is running, and the statistics it publishes. The cards follow the
installation: install an extension and its card appears, remove it and it goes.

## Use it

1. Switch the extension on and grant it **web.static**, **web.routes**, **web.origin**,
   **extensions.list** and **stats.read** (Plugins > Store).
2. Open **More > Dashboard** in the WebUI's top bar.
3. Choose the period (today, 3 days, 7 days). The page reads again every 10 seconds.

## What a card shows

- The extension's name, version and state: **running**, **stopped** (on, but its process
  is not up) or **off**.
- What it provides (`interface:…`, `engine:…`, `web`, …).
- Its statistics: whatever the extension records with `ctx.stats` (counters, gauges and
  timings). An extension that records nothing says so.

## For extension authors

Publish what is worth watching with `ctx.stats.incr`, `ctx.stats.gauge` and
`ctx.stats.observe`; the Dashboard shows it with no further work.

## Notes

- The Dashboard reads the Core only through the gateway (`extensions.list` and
  `stats.snapshot`, both read-only). The page asks this extension's own route, never the
  Core's HTTP API. It asks for **web.origin** only because the page needs your WebUI
  session to reach that route.
- It used to be the Control Deck, a panel of knobs for every setting. Settings are edited
  in the WebUI's Settings tab; that needs the Core's HTTP API, which an extension does not
  use.
