# 2 | How Linux turns bytes into can0

> **Your files:** [video](video.mp4) (about 2 min) · [visual guide](guide.html) (download and open in a browser) · [agent handoff](agent-handoff.md) · [full code](../code)

[Team rehearsal](../code/docs/team/README.md) · [Agent handoff](agent-handoff.md)

**You own the operating-system contribution.** A serial port delivers bytes in arbitrary chunks. A CAN application expects complete frames with identifiers and lengths. Your driver translates between them once. Standard tools and the dashboard can open independent sockets and see the same traffic.

## Follow the lifetime of a frame

Read [cartap.c](../code/module/cartap.c) by function name. The source order follows C declarations, so start near the bottom.

| Step | Where to look | What to explain |
|---|---|---|
| Load | `cartap_init` | Registers number 29 as a line discipline, a Linux handler for bytes arriving on a terminal device. The module can be loaded before any port exists. |
| Attach | `cartap_ldisc_open` | `ldattach` selects handler 29 for a port. The driver allocates a CAN network device, requests permanent listen-only mode and registers it. A configuration failure frees the device and aborts attachment. |
| Start | `cartap_net_open` | Bringing the interface up marks it running. The 500000 bit rate describes the CAN side, separate from 921600 baud serial. |
| Collect | `cartap_ldisc_receive_buf` | One callback can contain half a line or several. Keep partial bytes until LF. Discard an overlong line through its newline so the next line starts cleanly. UART errors have a separate counter. |
| Validate | [cartap_parse_line](../code/module/cartap_proto.h) | Check size and prefix, then syntax, XOR, then ranges. Return one reason so a malformed line increments one class. |
| Deliver | `cartap_handle_line` → `cartap_handle_frame` → `cartap_deliver` | `cartap_handle_line` sends valid lines on and counts rejected ones. For a data line, `cartap_handle_frame` sets the extended flag if needed, saves a black-box copy and fills a Linux packet buffer from `alloc_can_skb`. `cartap_deliver` calls `netif_rx`, and Linux copies the frame to every listener. |
| Health | `cartap_handle_status` | For a `$S` line, a new state digit calls `can_change_state`, which updates the state `ip -details link` prints and fills an error frame. A rise in the drop total sends an RX-overflow error frame. |
| Monitor | `cartap_line_alive`, `cartap_watchdog_cb` | Every valid line calls `cartap_line_alive`, which restarts the one-second timer and turns the carrier back on. If the timer runs out, `cartap_watchdog_cb` turns the carrier off. Only the watchdog controls the carrier. Member 3 owns the disconnect sequence. |

## Walk through the two branches

Take member 1's `$F,000001C4,8,07D0120000000000,54` plus LF. Eight useful bytes arrive as ID `1C4`. Linux never needs to know that this means engine RPM. Member 4 handles its meaning in user space.

Now change the final checksum to `55` without changing the payload. The parser returns `CARTAP_ERR_CHECKSUM`. The frame must never reach a gauge. By contrast, a valid `$S` reports device health. The state digit maps 0 to active, 1 to warning, 2 to passive and 3 to bus-off. Successive drop totals 3 and 3 mean three new losses followed by zero. Counting both totals would double-count the loss.

## Prove your part

Run the parser independently from the project root. It shares the same header as the module and needs no kernel privileges.

```bash
gcc -std=c11 -Wall -Wextra -Werror -O2 module/test_proto.c -o /tmp/ct-proto
/tmp/ct-proto
python3 -m unittest -v tests.test_wire_and_dbc.TestWireProtocol
make -C module W=1
```

Expect the parser to print `ALL PASSED`, the four wire tests to pass (one of them compiles the C parser and checks it against the firmware encoder) and `module/cartap.ko` to exist. Use matching headers for `uname -r`. Build before the root-run suite or use a clean writable copy. Ask 3 to start Terminal A in the [team guide](../code/docs/team/README.md). In B, use only the virtual test interface for this sequence.

```bash
ip -details -statistics link show can0
candump -n 10 -T 3000 can0
ethtool -S can0
cansend can0 123#DEADBEEF
ip -details -statistics link show can0
```

Check `LISTEN-ONLY` first. On the tested Ubuntu kernel the write returns `Permission denied` before the driver handles it. TX packets stay unchanged. A driver-level rejection can instead increment `tx_dropped`. A missing interface or unrelated error proves nothing. Keep the before/after counts.

Ask 3 to inject the malformed burst with F1. Compare `ethtool -S can0` before and after. Expect two more each for checksum, DLC/ID, format, short/prefix and too long. UART flags are outside this synthetic burst. Ask 4 to confirm invalid data did not appear as new frames.

## If something fails

- Module loaded but no interface — check the attachment process with 3. Loading registers the handler. Attaching creates the interface.
- Interface present but RX stays at zero — check that it is up, then compare incoming lines and per-reason errors with 1.
- Raw RX rises but the gauge is wrong — give 4 one identifier, DLC and payload. Keep Toyota-specific scaling outside the kernel.

**Bring to the discussion** — a parser result, a raw capture, TX before/after and a counter delta. Explain how the lock protects the flags shared by the timer and receive callbacks (`closing`, `running`, `carrier_lost`). Member 3 must cancel the timer before freeing that state. The benefit is shared Linux access and monitoring. Serial throughput remains the limit.
