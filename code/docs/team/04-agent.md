# Agent handoff | Member 4 · Dashboard and demo

Use with [the dashboard walkthrough](04-dashboard.md) in a full project copy.

> Own `dashboard/`, `tests/test_dashboard_server.py`, dashboard-specific boundary tests, `docs/presentation.html` and `docs/DEMO_RUNBOOK.md`. Coordinate test vectors with 1, delivery with 2 and the VM schedule with 3. Preserve the existing offline assets and standard-library fallback.
>
> Trace ID 452 and bytes 07D0120000000000 through the DBC, store, `/api/state` and browser. Expect Engine and 1562.5 RPM. Exercise the seven-byte message, negative steering, all five scenes, unknown IDs, multiple clients and malformed control messages. Check that control handling stays restricted to simulation.
>
> Run the named unittest groups in the walkthrough. Run `node --check dashboard/web/app.js` when Node is available. Verify `/api/state` updates and `/api/control` commands in standalone mode. Then use member 3's virtual serial feed with `--iface can0`, observe real kernel traffic alongside `candump` and record `sim_mode=false` plus increasing frame counts. Never use a standalone simulation result to certify the kernel.
>
> Keep the presentation aligned with what ran. Label optional designs clearly. Use the team's four equal speaking slots. If a test fails, isolate the first difference between raw data, decoded value, JSON and rendered value before editing code. Return commands, observed values, files changed, remaining manual checks and a short rehearsal script. Avoid new UI features unless a confirmed problem requires them.
