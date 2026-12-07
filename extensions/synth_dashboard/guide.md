# Dashboard

The Dashboard of the WebUI, the **Control Deck**: a knob, toggle, selector or field for every
adjustable value on this SyntH, grouped by component, with the Commands card (run a plugin
action, switch a plugin on or off, send a one-shot prompt to the agent), a group index, a
search box and an **Advanced** switch. The readouts on top (uptime, sessions, components,
version, mood, controls) follow the SyntH.

The **Extensions** button swaps the Control Deck for a card per installed extension, and one
for the Core: what each provides, whether it is running and the statistics it publishes.

## Use it

1. Switch the extension on and grant it **web.static**, **web.routes**, **web.origin**,
   **extensions.list** and **stats.read** (Plugins > Store).
2. Open **More > Dashboard** in the WebUI's top bar.
3. Turn a knob, flip a toggle, or type in a field: it is saved a moment later. Double-click a
   knob to type an exact value.

## Notes

- The Control Deck reads and writes the settings through the WebUI's own HTTP API, as the
  person using it, which is why the extension asks for **web.origin**. It makes the same
  calls the Dashboard made before it became an extension, and no others.
- The Extensions view asks only this extension's own route and reads the Core through the
  gateway (`extensions.list` and `stats.snapshot`, both read-only).
