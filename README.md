# PoolFlex for Home Assistant

Watch your pool pump against its schedule and see whether each scheduled run completed. If you choose to, report it to PoolFlex.

This version is **observe-only**: it never switches the pump.

The PoolFlex icon and logo show in Home Assistant 2026.3 and later; older versions show a placeholder.

## What it does

For each pump you add (Settings → Devices & services → Add integration → PoolFlex):

| Entity | Shows |
|---|---|
| Run status | Waiting for the schedule, in the scheduled window, complete, partial, or didn't run |
| Ran this window | Minutes the pump ran in the current or most recent window |
| Reporting to PoolFlex | Whether the last report went through (only while reporting is on) |

### Pump type

Choose it when you add the pump, or later under Configure → "Change the pump, its type or schedule".

- **Fixed speed:** one speed, switched on and off by a schedule. You enter the schedule, and each window is judged as described below.
- **Variable speed:** the pump has its own controller and schedule, and the switch in front of it only supplies power, so it stays on. You don't enter a schedule. Run status shows "Learning the pump's run" for now: a later version learns the pump's daily run from its power and judges each day against it.

The pump counts as running when its 5-minute average power is at least 80% of its steady peak (the highest 5-minute average in 24 hours), and never below 0.05 kW. A window is complete when it ran to within 10 minutes of its scheduled length.

## Reporting to PoolFlex (optional)

Reporting is **off** unless you turn it on.

1. Sign up at [getpoolflex.com/connect](https://www.getpoolflex.com/connect?program=hacs-integration). PoolFlex emails you a code.
2. Tick "Report this pump to PoolFlex" during setup, or choose "Start reporting" in the integration's options, then enter the code.

**What's sent**, every minute:
- the pump's power: current, and the last 24 hours as 5-minute averages;
- its schedule and run results;
- Home Assistant's time zone;
- the versions of Home Assistant and this integration.

**What's never sent:** other devices, your location, your Home Assistant address, or any passwords.

**To stop**, use "Stop reporting" in the options, and choose whether PoolFlex deletes your pump's data within 30 days or right away. Removing the pump from Home Assistant also stops reporting, and its data is deleted within 30 days.

Privacy policy: [getpoolflex.com/privacy](https://www.getpoolflex.com/privacy).

## Development

```bash
uv sync
uv run pytest
```

`tests/test_core.py` also checks that the run maths in `core.py` matches the PoolFlex agent's. The agent's source isn't public, so those checks are skipped unless `POOLFLEX_AGENT_SRC` points at it; PoolFlex's own CI runs them on every agent change.

For an end-to-end run against a local copy of the site, see `tests/e2e_local.py`.

## License

Apache-2.0; see `LICENSE` and `NOTICE`.
