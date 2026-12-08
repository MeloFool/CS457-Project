# Sprint 5 – Impairment Testing, Stateful Reconnection, and Project Retrospective

**Project:** Penalty Shootout (two-player CLI game over TCP)
**Author:** Luke Lowther (LL)
**Course:** CS 457 Internet and Networks, Colorado State University, Fall 2026
**Date:** 12/07/2026
**Repository:** https://github.com/MeloFool/CS457-Project
**Game Server FQDN:** `server.lowther.edu` → `192.168.20.100` (TCP 8080)

---

## Sprint 5 Deliverables

| Deliverable | File |
|---|---|
| This report | [`sprint_5_report.md`](sprint_5_report.md) |
| Packet capture on the impaired R1 ↔ Server link | [`sprint_5_degraded_network.pcap`](sprint_5_degraded_network.pcap) |
| Video walkthrough | [`sprint_5_video_walkthrough.mp4`](sprint_5_video_walkthrough.mp4) |
| Wireshark screenshots | [`sprint_5_screenshots/`](sprint_5_screenshots/) |
| Raw server and client console output from the reconnect test | [`console_log.txt`](console_log.txt) |
| Source code | [`../src/server.py`](../src/server.py), [`../src/client.py`](../src/client.py), [`../src/protocol.py`](../src/protocol.py) |

---

## Test Environment

The topology is the same one I built and verified in Sprint 4 ([`../sprint_4/sprint_4_network_report.md`](../sprint_4/sprint_4_network_report.md)): one Cisco IOSv router and three subnets in Cisco Modeling Labs.

| Node | Interface | Address | Notes |
|---|---|---|---|
| `LL-R1` | Gi0/1 | 192.168.10.1/24 | Subnet A gateway, DHCP `CLIENT1_POOL` |
| | Gi0/2 | 192.168.11.1/24 | Subnet B gateway, DHCP `CLIENT2_POOL` |
| | Gi0/3 | 192.168.20.1/24 | Subnet C gateway (server subnet); **impaired link** |
| | Gi0/0 | 192.168.255.87 (DHCP) | Outside interface to `ext-conn-0` (NAT mode), NAT overload for all three inside subnets |
| `LL-Client1` | eth0 | 192.168.10.2/24 | DHCP lease (`.1` excluded) |
| `LL-Client2` | eth0 | 192.168.11.2/24 | DHCP lease (`.1` excluded) |
| `LL-Server` | eth0 | 192.168.20.100/24 | Static, default via 192.168.20.1 |

R1 is the default gateway for all three subnets (connected routes only, plus `S* 0.0.0.0/0` via 192.168.255.1 learned from DHCP on Gi0/0), the DHCP server for both client subnets, and the authoritative DNS server (`ip host server.lowther.edu 192.168.20.100`). The server runs `python3 server.py -p 8080` and both clients run `python3 client.py -i server.lowther.edu -p 8080`, so every connection in this sprint also exercises the Sprint 4 DNS path.

---

# Part A: Impairment & Stateful Reconnection Testing

## A.1 CML Link Condition Parameters

I applied a CML Link Condition to the `LL-R1 G0/3 ↔ LL-Server E0` link. I chose the server link on purpose: every game message from either client crosses it, so a single impairment degrades both players' connections at once.

| Parameter | Setting | Requirement |
|---|---|---|
| Latency | 100 ms | 100–250 ms |
| Jitter | 20 ms | 20 ms |
| Loss | 10% | 5–10% |
| Bandwidth | 0 kbps (unlimited) | — |
| State | Enabled | — |

![CML Link Condition on the LL-R1 G0/3 to LL-Server E0 link](sprint_5_screenshots/sprint_5_link_condition.png)

*The CML link settings panel for the selected G0/3 ↔ E0 link (highlighted in the topology on the left, with the impairment icon on the link). The boxed Link Condition shows bandwidth 0 kbps, latency 100 ms, jitter 20 ms and loss 10%, with Enable switched on. This proves the impairment was active on the server link and that every value is inside the assignment's ranges.*

The measured round trip through the impaired link was about 230 ms (the stream 4 handshake in Section A.2.3), which falls within the required 100–250 ms RTT. That is consistent with the 100 ms delay being applied in each direction (about 200 ms), plus jitter and processing time.

## A.2 Wireshark Link Degradation Analysis

### Capture overview

`sprint_5_degraded_network.pcap` was captured on the impaired R1 ↔ Server link. It holds 491 frames over about 350 s: two full matches, plus one Ctrl+C and reconnect during the second match. Wireshark identifies five TCP streams:

| Stream | Client endpoint | Role |
|---|---|---|
| 0 | 192.168.10.2:42772 | Match 1, Player 1 |
| 1 | 192.168.11.2:56668 | Match 1, Player 2 |
| 2 | 192.168.10.2:43304 | Match 2, Player 1 (before Ctrl+C) |
| 3 | 192.168.11.2:33704 | Match 2, Player 2 |
| 4 | 192.168.10.2:58950 | Match 2, Player 1 after reconnecting |

The capture also confirms the routed path. On the server link, client-to-server packets have TTL 63, source MAC `52:54:00:e1:15:3a` (R1 Gi0/3) and destination MAC `52:54:00:04:2a:f6` (the server). The IP addresses are unchanged end to end, so each packet crossed exactly one router hop, and R1 rewrote the Ethernet header. Server-to-client packets leave the server with TTL 64.

Some background traffic in the capture is unrelated to the game: DHCP Discover broadcasts from the server's own MAC (a background DHCP client on the server node; R1 has no pool for Subnet C, so nothing answers and the static address is unaffected), plus Cisco Loopback, CDP and MOP frames from R1.

### Expert Information summary

![Wireshark Expert Information for the degraded capture](sprint_5_screenshots/sprint_5_TCP_Recovery_Events.png)

*Wireshark's Expert Information for the whole capture, with the Retransmission (8), Out-Of-Order (4), Duplicate ACK (4), Previous segment(s) not captured (6) and Connection reset (1) rows boxed. Every one of these is a TCP-level recovery event caused by the 10% loss and 20 ms jitter; none of them shows up as an error in the game.*

| Expert Info event | Count | Frames | What it means here |
|---|---|---|---|
| Retransmission | 8 | 93, 154, 162, 365, 431, 434, 450, 461 | A sender's RTO fired and it resent unacknowledged data |
| Out-Of-Order | 4 | 95, 98, 292, 436 | A resent segment arriving after later data, filling a gap |
| Duplicate ACK | 4 | 92, 96, 291, 315 | Receiver repeating its last ACK because a gap is open |
| Previous segment(s) not captured | 6 | 91, 94, 161, 290, 435, 457 | A segment arrived after a sequence gap (the earlier one was lost) |
| ACKed segment that wasn't captured | 1 | — | An ACK covering data the capture never saw |
| Connection reset (RST) | 1 | 385 | My Ctrl+C on Client 1 (the reconnect test) |
| D-SACK Sequence | 5 | — | Receiver reporting it got the same data twice |
| Ambiguous ACK following Karn's definition | 7 | — | ACK of retransmitted data, excluded from RTT estimation |
| TCP keep-alive / ACK to a keep-alive | 55 / 48 | — | Server's `SO_KEEPALIVE` probes during idle turns |
| SYN / SYN-ACK / FIN | 5 / 5 / 8 | — | Five connections opened; FINs from the normal match endings |

### A.2.1 TCP retransmissions (`tcp.analysis.retransmission`)

![Retransmission filter with frame 93 expanded](sprint_5_screenshots/sprint_5_tcp_analysis_retransmission.png)

*The `tcp.analysis.retransmission` filter shows all 8 retransmissions. Frame 93 is expanded: Wireshark reports "The RTO for this segment was: 1.021073 seconds, RTO based on delta from frame: 90", and the bytes pane shows the resent payload is Client 1's `CHOOSE` message. This proves the loss was recovered by TCP's retransmission timer, not by my application.*

| Frame | Direction | Notes |
|---|---|---|
| 93 | 42772 → 8080 (Client 1 → server) | `CHOOSE` resent 1.021 s after the original in frame 90 |
| 154 | 8080 → 42772 (server → Client 1) | |
| 162 | 42772 → 8080 (Client 1 → server) | |
| 365 | 43304 → 8080 (Client 1 → server) | |
| 431 | 8080 → 33704 (server → Client 2) | Resends frame 427 about 2.5 s later (backed-off RTO) |
| 434 | 33704 → 8080 (Client 2 → server) | |
| 450 | 8080 → 58950 (server → reconnected Client 1) | |
| 461 | 8080 → 58950 (server → reconnected Client 1) | |

Retransmissions happen in both directions and in four of the five streams, including stream 4 after the reconnect, which is what I expected from random loss on a link that carries every connection.

The timers tell the story of RTO behaviour. Most retransmissions fired roughly 0.46–0.72 s after their originals. Frame 93 waited 1.021 s, and frame 431 resent frame 427 about 2.5 s after the original, which is exponential backoff: the earlier attempt also went unacknowledged, so the kernel doubled the timeout. The ACK for that data (frame 432) arrived about 2.6 s after the original was sent. From the player's side, that stretch is a 2.6 s pause before the next prompt appears.

### A.2.2 Duplicate ACKs and out-of-order delivery (`tcp.analysis.duplicate_ack`)

![Duplicate ACK, out-of-order and lost-segment filter with frame 92 expanded](sprint_5_screenshots/sprint_5_tcp_analysis_duplicate_ack.png)

*Filter `tcp.analysis.duplicate_ack || tcp.analysis.out_of_order || tcp.analysis.lost_segment`. Frame 92 is expanded to show "This is a TCP duplicate ack", "Duplicate to the ACK in frame: 88" and Duplicate ACK #1, with an iRTT of 226.565 ms. The list shows the full gap, dup-ACK, fill pattern: frames 91/94 arrive after a gap, 92/96 are the duplicate ACKs, and 95/98 are the out-of-order resends that close the gap.*

The clearest loss event is frames 90–99 in match 1, at the end of round 1:

1. **Frame 90:** Client 1 sends `CHOOSE` for kick 2 (its dive, `LEFT`).
2. The server resolves the kick and sends `KICK_RESULT` to both players. Those segments are dropped by the impaired link.
3. **Frames 91 and 94:** the server's next data (`SCORE_UPDATE` + `KICK_START`, Seq=464) reaches Client 2 and Client 1 respectively. Wireshark flags both as "Previous segment not captured" because bytes 337–463 (the `KICK_RESULT`) are missing.
4. **Frames 92 and 96:** each client answers the gap with a duplicate ACK. Frame 92 (Client 2) repeats the ACK from frame 88; frame 96 (Client 1) repeats the ACK from frame 81. Both still acknowledge 337, which tells the server exactly where the hole is.
5. **Frame 93:** Client 1's `CHOOSE` is retransmitted after 1.021 s. My reading of this is that the lost `KICK_RESULT` was also carrying the server's acknowledgment of the `CHOOSE`, so one dropped server segment caused both the gap and the client's timeout.
6. **Frames 95 and 98:** the server resends `KICK_RESULT` (Seq=337, Len=127) to each client. Wireshark labels these Out-Of-Order because they arrive after higher-sequence data. The receivers' TCP stacks now have bytes 337 onward in order and hand them to the application.

Because of newline-delimited framing, `MessageReader` simply receives `KICK_RESULT`, `SCORE_UPDATE` and `KICK_START` in the correct order in its buffer and parses three lines. The client printed the result, the round table and the next prompt normally; the only symptom was a short delay.

Points worth noting from this part of the analysis:

- **All four duplicate ACKs are #1.** There was never a triple duplicate ACK, so fast retransmit never triggered. Every recovery in this capture was driven by the retransmission timeout instead. That follows from the shape of my traffic: a turn-based game has only one or two small segments in flight at a time, so after a loss there are not enough later segments to generate three duplicate ACKs.
- **D-SACK (5 events) shows some retransmissions were spurious.** A D-SACK means the receiver got the same bytes twice: the original was only delayed (by the 20 ms jitter on top of 100 ms latency) rather than lost, and the RTO fired before its ACK came back.
- **Karn's algorithm (7 ambiguous ACKs).** When an ACK covers retransmitted data, the sender cannot tell whether it acknowledges the original or the resend, so it does not use that sample for its RTT estimate. Wireshark marks those ACKs, which is why there are 7 of them alongside the 8 retransmissions.
- **Frame 315 is not a loss signal.** Wireshark counts it as a duplicate ACK of frame 309, but it is really Client 2's delayed reply to keep-alive probe 312, and it arrived after the server had already sent `LOCKED_IN` (frame 313). A keep-alive probe deliberately re-sends a sequence number the receiver has already acknowledged, so the reply looks identical to a duplicate ACK. The 55 keep-alives in the capture come from the `SO_KEEPALIVE` setting I added to the server this sprint (Section A.3.1); in a turn-based game the connection sits idle while a player decides, so the 5 s idle timer fires often.

### A.2.3 Timeouts and RTT delays

![Stream 4 three-way handshake showing about 230 ms RTT](sprint_5_screenshots/sprint_5_tcp_delay.png)

*Frames 395–397 are the three-way handshake of the reconnected Player 1 (stream 4, source port 58950). The delta-time column shows SYN → SYN/ACK in 0.111090 s and SYN/ACK → ACK in 0.120286 s, annotated "~230 ms RTT". This confirms the Link Condition put the round trip inside the required 100–250 ms range.*

| Measurement | Value | Source |
|---|---|---|
| Stream 4 handshake, SYN → SYN/ACK | 0.111090 s | frames 395 → 396 |
| Stream 4 handshake, SYN/ACK → ACK | 0.120286 s | frames 396 → 397 |
| Stream 4 handshake round trip | ≈ 231 ms | sum of the two |
| iRTT, stream 1 | 226.565 ms | Wireshark SEQ/ACK analysis |
| iRTT, stream 0 | 442.511 ms | Wireshark SEQ/ACK analysis (first connection's handshake was slower) |
| Typical ACK delay seen at the capture point | ≈ 0.1 s | |
| Frame 93 retransmission timeout | 1.021073 s | Wireshark RTO, based on frame 90 |
| Frame 431 retransmission timeout | ≈ 2.5 s (backed off) | resends frame 427 |
| Other retransmission timeouts | ≈ 0.46–0.72 s | |

The two kinds of delay show up very differently in play. The constant ~230 ms RTT just adds a fixed lag between submitting a choice and seeing the result. A loss adds a full RTO on top: about 0.5–1 s normally, and 2.6 s in the backed-off case around frame 431. The stream 0 iRTT of 442.511 ms shows how jitter and loss can also stretch a single handshake well beyond the average.

## A.3 Stateful Reconnection Testing

### A.3.1 What changed in the code this sprint

Before Sprint 5, any disconnect during a match ended it with a forfeit. I reworked disconnect handling so a dropped player can rejoin without losing anything. Each change is in [`../src/server.py`](../src/server.py) or [`../src/client.py`](../src/client.py):

- **Hold the seat instead of ending the match.** `handle_disconnect()` now removes the socket but keeps every field of `GameState` (round, kick ID, shooter/keeper, scores, history, the opponent's pending choice) in memory. It marks the seat `TEMPORARILY_DISCONNECTED`, starts a 60 s `threading.Timer` (`GRACE_PERIOD_SECONDS`), logs the preserved state, and sends the opponent `OPPONENT_DISCONNECTED {player_id, grace_seconds}`. If the timer expires, `expire_held_seat()` ends the match with a `GAME_OVER (FORFEIT)` for the player who stayed.
- **Re-attach the returning player.** In `on_connect()`, if a match is in progress and a seat is held, the new connection takes that seat (`reattach_player()`). The server cancels the timer, sends `STATE_RESUME {player_id, reconnected_player, round, kick_id, shooter, keeper, scores, history}` to both players, and re-sends `KICK_START` only to the returning player. The returning player's pending choice was cleared at disconnect time, so they choose again; the opponent's locked-in choice is kept, so they don't have to repeat it. The player is identified by the held seat, not by a credential, because the assignment's relaunch command (`python3 client.py -i server.lowther.edu -p 8080`) has no ID flag. This is a known limitation (Part B).
- **`threading.Lock` → `threading.RLock`.** This fixes a latent deadlock. `handle_client()` calls `process_message()` while holding the lock; if a send inside it raised `OSError`, the exception handler called `handle_disconnect()`, which tried to acquire the same lock again. With a non-reentrant lock that thread would block on itself forever and freeze the whole server. A re-entrant lock lets the same thread take it twice.
- **`send_quietly()` for broadcasts.** Previously, if a broadcast to the opponent failed because the opponent's socket was dead, the exception surfaced in the *sender's* thread and disconnected the wrong player. Now broadcast sends ignore `OSError`; the dead player's own worker thread sees the failure on `recv()` and handles its own disconnect.
- **Only evict the socket that owns the seat.** `handle_disconnect()` returns immediately unless `state.players[player_id]` is the very socket being closed. A late error on an old socket can therefore never remove a newer, re-attached connection. Stale grace timers check that they are still the live timer for that seat before acting, and `start_match()` cancels all held-seat timers.
- **TCP keepalive on accepted sockets** (`SO_KEEPALIVE`, `TCP_KEEPIDLE` 5 s, `TCP_KEEPINTVL` 2 s, `TCP_KEEPCNT` 3). With 10% loss, the RST from a dropped client can itself be lost. The server would then keep a half-open socket in the seat, the seat would never be marked as held, and the returning player would get `GAME_FULL`. With keepalive the server detects a dead peer within about 11 s (5 + 3 × 2) and moves the seat into the grace period.
- **Client: Ctrl+C is an abortive close.** The client used to send `QUIT` on Ctrl+C, which the server correctly treats as a forfeit, so reconnection could never be tested. Now Ctrl+C sets `SO_LINGER` to `(on, 0)` and closes the socket without sending `QUIT`; the kernel sends a TCP RST and the server sees `ConnectionResetError`, the same thing it would see after a crash. Ctrl+D (EOF) still sends `QUIT` and forfeits deliberately. The client also prints `OPPONENT_DISCONNECTED` and `STATE_RESUME`.

### A.3.2 Test procedure

During match 2, with Player 1 shooting at round 4, kick 7 and the score at P1 3 – P2 2, I pressed Ctrl+C on LL-Client1, waited, and then relaunched the client with the same command. The full, untrimmed output of both matches is in [`console_log.txt`](console_log.txt); the relevant parts are below.

### A.3.3 Server console: abrupt disconnect, preserved state, reconnect

```text
LL-Server:~/CS457-Project/src# python3 server.py -p 8080
[SERVER] Listening on 0.0.0.0:8080
...
[SERVER] Player 1 connected from ('192.168.10.2', 43304)
[SERVER] Both players connected, match starting.
[SERVER] Player 2 connected from ('192.168.11.2', 33704)
[SERVER] Kick 1: P1 shot RIGHT, P2 dove LEFT -> GOAL
[SERVER] Kick 2: P2 shot CENTER, P1 dove CENTER -> SAVE
[SERVER] Kick 3: P1 shot CENTER, P2 dove LEFT -> GOAL
[SERVER] Kick 4: P2 shot CENTER, P1 dove RIGHT -> GOAL
[SERVER] Kick 5: P1 shot RIGHT, P2 dove CENTER -> GOAL
[SERVER] Kick 6: P2 shot LEFT, P1 dove RIGHT -> GOAL
[SERVER] Player 1 disconnected: caught ConnectionResetError: [Errno 104] Connection reset by peer
[SERVER] Player 1 marked TEMPORARILY_DISCONNECTED. Game state preserved in memory for 60s: round 4, kick 7, shooter P1, scores P1 3 - P2 2, 3 completed round(s) in history
[SERVER] Notified Player 2 (OPPONENT_DISCONNECTED).
[SERVER] Player 1 reconnected from 192.168.10.2:58950. Re-attached new socket to the active session.
[SERVER] Sending STATE_RESUME to both players: round 4, kick 7, shooter P1, scores P1 3 - P2 2, 3 completed round(s) in history
[SERVER] Player 1 connected from ('192.168.10.2', 58950)
[SERVER] Kick 7: P1 shot RIGHT, P2 dove LEFT -> GOAL
[SERVER] Kick 8: P2 shot CENTER, P1 dove LEFT -> GOAL
[SERVER] Kick 9: P1 shot CENTER, P2 dove RIGHT -> GOAL
[SERVER] Kick 10: P2 shot CENTER, P1 dove RIGHT -> GOAL
[SERVER] Game over: P1 wins {1: 5, 2: 4}
...
```

The server caught `ConnectionResetError` (the RST from Ctrl+C), marked Player 1 `TEMPORARILY_DISCONNECTED`, and logged the exact state it was holding: round 4, kick 7, shooter P1, P1 3 – P2 2, three rounds of history. When the new connection arrived from port 58950, the logged state was identical, so nothing changed during the grace period. Kick numbering then continues at 7, not 1, and the match finished normally at P1 5 – P2 4.

### A.3.4 Client 1 console: drop and rejoin

```text
--- Round 4, Kick 7 ---
        ______________________
       |  LEFT | CENTER | RIGHT |
       |_______|________|_______|
YOUR TURN (SHOOTER): choose where to shoot.
Where do you shoot? [L]eft / [C]enter / [R]ight: ^C
[CLIENT] Connection dropped (Ctrl+C). Run client.py again to rejoin the match.
LL-Client1:~/CS457-Project/src# python3 client.py -i server.lowther.edu -p 8080
[CLIENT] Resolved server.lowther.edu -> 192.168.20.100
[CLIENT] Connected to server.lowther.edu (192.168.20.100:8080)

[CLIENT] STATE_RESUME received: You reconnected. Resuming match.
Round 4, Kick 7: Player 1 shooting, Player 2 in goal.
 Round |   P1   |   P2
-------+--------+-------
    1  |  GOAL  |  miss
    2  |  GOAL  |  GOAL
    3  |  GOAL  |  GOAL
Score: You 3 - Opponent 2

--- Round 4, Kick 7 ---
        ______________________
       |  LEFT | CENTER | RIGHT |
       |_______|________|_______|
YOUR TURN (SHOOTER): choose where to shoot.
Where do you shoot? [L]eft / [C]enter / [R]ight: R
[CLIENT] Choice locked in. Waiting for opponent...

[RESULT] You shot RIGHT, keeper dove LEFT -> GOAL!
Score: You 4 - Opponent 2
...
========================================
GAME OVER - YOU WIN! (WIN)
Score: You 5 - Opponent 4
========================================
```

The relaunched client got no `WELCOME` (it was not treated as a new player) and went straight to `STATE_RESUME`. Its view matches the state before the drop on every point the assignment asks about:

| | Before Ctrl+C | After `STATE_RESUME` |
|---|---|---|
| Score | P1 3 – P2 2 (round 3 table) | You 3 – Opponent 2 |
| Turn order | Round 4, Kick 7, Player 1 shooting | Round 4, Kick 7, Player 1 shooting, Player 2 in goal |
| Board (round history) | R1 GOAL/miss, R2 GOAL/GOAL, R3 GOAL/GOAL | identical |

The re-sent `KICK_START` then re-prompted the same kick, and play continued.

### A.3.5 Client 2 console: the opponent's view

```text
--- Round 4, Kick 7 ---
        ______________________
       |  LEFT | CENTER | RIGHT |
       |_______|________|_______|
YOUR TURN (KEEPER): choose where to dive to block.
Where do you dive? [L]eft / [C]enter / [R]ight: 
[CLIENT] Opponent (Player 1) disconnected. Server is holding the match for 60s while they reconnect...

[CLIENT] STATE_RESUME received: Player 1 reconnected. Resuming match.
Round 4, Kick 7: Player 1 shooting, Player 2 in goal.
 Round |   P1   |   P2
-------+--------+-------
    1  |  GOAL  |  miss
    2  |  GOAL  |  GOAL
    3  |  GOAL  |  GOAL
Score: You 2 - Opponent 3
 
Invalid input. Please enter L, C, R (or LEFT/CENTER/RIGHT).
Where do you dive? [L]eft / [C]enter / [R]ight: L

[RESULT] Opponent shot RIGHT, keeper dove LEFT -> GOAL!
Score: You 2 - Opponent 4
...
```

Player 2 stayed connected the whole time, was told the server was holding the match for 60 s, and then received the same `STATE_RESUME` (scores shown from Player 2's perspective). Because Player 2 had not chosen yet, its prompt was still open; the blank entry after the resume message was rejected locally by the client's input validation, and the next entry (`L`) counted for kick 7. I discuss this prompt behaviour in the retrospective.

### A.3.6 The same event in the packet capture

The reconnect is visible in `sprint_5_degraded_network.pcap`, which ties the console output to the wire:

| Frame(s) | Time from capture start | Event |
|---|---|---|
| 385 | ~284.4 s | RST from 192.168.10.2:43304 (Ctrl+C on Client 1; the only RST in the capture) |
| 386 | ~285.2 s | Server → Client 2: `OPPONENT_DISCONNECTED {"player_id": 1, "grace_seconds": 60}` |
| 395–397 | ~300.0 s | New three-way handshake from source port 58950, about 15.6 s after the RST |
| 398, 399 | | `STATE_RESUME` to both players: round 4, kick 7, shooter P1, keeper P2, scores P1 3 – P2 2, history for rounds 1–3 |
| 402 | | `KICK_START` re-sent to the returning Player 1 only |

Player 1 was gone for about 15.6 s, well inside the 60 s grace period. The new connection is a different TCP stream (stream 4, new ephemeral port), which confirms the resume happened at the application layer: TCP itself has no idea the two connections belong to the same player, and only the server's held seat ties them together. The reconnect also happened under the full impairment, and stream 4 later needed two retransmissions (frames 450 and 461) without any effect on the game.

---

# Part B: Architectural Choices & Project Retrospective

## B.1 Architectural Model: Threads vs. Selectors

### What I built

I chose **one thread per client** using `threading`, as I first designed in Sprint 2 ([`../sprint_2_concurrency.md`](../sprint_2_concurrency.md)).

- **Server main thread** only binds, listens and loops on `accept()`. For each connection it enables keepalive, registers the player in `on_connect()`, and starts a daemon worker thread.
- **Server worker threads** each run `handle_client()`, which blocks on `recv()` for one socket. When a complete message arrives, the worker takes `state.lock`, validates and applies the message, and sends any replies or broadcasts before releasing the lock.
- **Grace-period timers** (`threading.Timer`) are a third kind of thread, created only while a seat is held. They take the same lock before acting.
- **Client** uses two threads: a listener thread owns `recv()` and prints server messages, while the main thread blocks on `input()`. They coordinate with a `threading.Lock` around `ClientState` and a `threading.Event` (`turn_event`) that the listener sets when a `KICK_START` arrives. A second `Event` signals game over.

The client is the clearest argument for threads: `input()` blocks, and the client must still print `KICK_RESULT`, `OPPONENT_DISCONNECTED` or `STATE_RESUME` while the player is thinking. A selectors loop cannot wait on `input()` portably, so it would need non-blocking stdin handling or a thread anyway.

### Why threads over selectors for this project

With threads, each connection's logic is plain sequential code: read, parse, handle, loop. A `selectors` design would turn the server into an explicit event loop, with a per-socket state machine, per-socket read buffers kept in a dictionary, and non-blocking writes that may complete partially and need their own output buffers. For a game that only ever has two players, that machinery adds code and bugs without any benefit I could measure. The game logic itself (validate a choice, resolve a kick, broadcast) is the same in both designs; the difference is only in how I/O is multiplexed.

### Trade-off evaluation

| Concern | Thread-per-client (what I built) | `selectors` event loop |
|---|---|---|
| **Resource overhead** | One OS thread and stack per client, plus a timer thread per held seat. At most about four threads total here: negligible. | One thread total; per-connection cost is a small buffer object. Wins at large scale. |
| **Context switching** | The kernel switches between threads when a `recv()` returns. With two players exchanging a few messages per kick, switches are rare. The GIL is not a factor because the threads spend almost all their time blocked in I/O, which releases it. | No thread switches; the loop dispatches ready sockets itself. |
| **Synchronization** | Required. All shared `GameState` is guarded by a single `RLock`; the client uses a `Lock` plus two `Event`s. Getting this right was the hardest part of Sprint 5 (the re-entrancy deadlock, below). | Mostly unnecessary, since only one thread touches state. Timers would be loop callbacks instead of threads. |
| **State isolation** | Each worker's `MessageReader` buffer is local to its thread, so per-connection framing state needs no lock; only `GameState` is shared. | Per-connection buffers live in one shared structure but are only touched by the loop thread. |
| **Blocking hazards** | `sendall()` runs while the lock is held. A client whose receive window fills (very slow or stalled) would block the sending thread and therefore every other thread waiting on the lock. | Writes are non-blocking; a slow client just accumulates an output buffer. |
| **Scalability** | Fine for tens of connections; not for thousands (memory per thread, scheduler load, lock contention). | Scales to thousands of sockets on one thread; `asyncio` gives the same model with easier syntax. |

**Lock granularity.** I deliberately used one coarse lock instead of per-field or per-player locks. Validation, state change, kick resolution and both players' broadcasts happen in one critical section, which is what guarantees both clients see the same result in the same order and that a kick can never be resolved twice. With two players, contention is trivial. The cost of the coarse lock is the blocking `sendall()` issue above. The fix I would use is a **per-client send queue** (`queue.Queue`) with a dedicated writer thread per client: the critical section would only enqueue messages, which never blocks, and each writer thread would drain its own queue to its own socket. That keeps ordering per client and removes network speed from the lock's hold time. I did not need it at this scale, so I don't use `queue` today.

**Re-entrancy.** My Sprint 2 design argued that a single lock makes deadlock impossible because there is no lock ordering to get wrong. That was true for two threads, but it missed the case where one thread re-acquires the lock it already holds via an error path. Switching to `RLock` was the right fix because the nested call is intentional (the disconnect handler must run atomically whether or not the caller holds the lock).

## B.2 Library Choices and Rationale

The project uses only the Python standard library; there is nothing to install on the Alpine nodes in CML. These are the actual imports:

| Library | Used in | What it does for the project | Why I chose it |
|---|---|---|---|
| `socket` | server, client | TCP listening socket, `accept()`, `connect()`, `recv()`, `sendall()`; `SO_REUSEADDR`; `SO_KEEPALIVE` with `TCP_KEEPIDLE`/`TCP_KEEPINTVL`/`TCP_KEEPCNT`; `SO_LINGER` for the abortive close; `gethostbyname()` for DNS | The course is about sockets, and the raw API gives direct control over the TCP options this sprint depended on (keepalive timing and RST on Ctrl+C). `gethostbyname()` uses the node's resolver, which is R1's DNS, so `server.lowther.edu` resolves without hard-coded IPs. |
| `threading` | server, client | `Thread` workers, `RLock`/`Lock`, `Timer` for the 60 s grace period, `Event` for client turn signalling | Matches the thread-per-client model; `Timer` gave me the grace period without writing a scheduler, and `Event` lets the input thread wait for the listener without polling the socket. |
| `json` | protocol | Encodes/decodes each message as one JSON object | Self-describing, human-readable messages (I could read the `CHOOSE` payload straight from Wireshark's bytes pane), and adding fields like `grace_seconds` or `history` doesn't break the parser. |
| `argparse` | server, client | `-p` and `-i` command-line flags, port range validation, help text | Gives the required CLI interface with clear usage errors for free. |
| `struct` | client | Packs the `linger` struct `(1, 0)` for `SO_LINGER` | `setsockopt` needs the C `struct linger` in binary form; `struct.pack("ii", 1, 0)` is the standard way to build it. |
| `sys` | server, client | `sys.exit()` on DNS/connection failure and on shutdown | Clean, explicit exit codes. |

How they fit the custom protocol: `protocol.py` frames messages as newline-delimited JSON. `json.dumps()` never emits a raw newline, so the newline is an unambiguous message boundary, and `MessageReader` buffers bytes across `recv()` calls until it has a full line. That framing is what made the TCP-level chaos in Part A invisible to the game: when a retransmitted segment filled a gap, the buffer simply received several complete lines at once and processed them in order.

## B.3 Project Retrospective

### What went right

- **Server-authoritative design with `kick_id`.** The server is the only place outcomes are decided; clients just submit `CHOOSE`. Every kick-related message carries `kick_id`, so stale or duplicated choices are rejected (`STALE_KICK`, `ALREADY_SUBMITTED`) instead of corrupting state. That made reconnection much simpler: resuming is just "send the current state and the current `kick_id`".
- **A clear protocol schema.** Small, explicit message types with fixed fields, plus named error codes, made the protocol easy to debug in Wireshark and easy to extend. Adding `OPPONENT_DISCONNECTED` and `STATE_RESUME` this sprint did not require changing any existing message.
- **Newline-delimited framing survived a hostile link.** Eight retransmissions, four out-of-order segments and one dropped multi-message burst produced zero application errors.
- **Network deployment.** The CML topology from Sprint 4 (DHCP, router DNS, NAT) worked unchanged as the base for impairment testing, and the TTL 63 / MAC rewrite evidence shows traffic really was routed through R1.
- **Resilience mechanisms.** The grace period, seat re-attachment, keepalive and the abortive-close client together turned a crash mid-match from "game over" into a 15.6 s pause with nothing lost.

### Roadblocks and what I learned from them

- **NAT uplink down.** R1 Gi0/0 to `ext-conn-0` stayed down/down. The cause was the link's "Running" toggle on the router side being off in CML. Once I enabled it, Gi0/0 got its DHCP address (192.168.255.87) and default route, and `apk`/`git` worked from the nodes through NAT. Lesson: in a simulator, check the simulated link state before debugging the router config.
- **Disconnect handling that was wrong in several ways at once.** The original design ended the match on any drop, Ctrl+C in the client sent `QUIT` (which defeated reconnection by design), a failed send inside a locked section could deadlock the server, and a failed broadcast blamed the player who sent the message rather than the dead one. None of these appeared in normal play; they only surfaced when I started breaking connections on purpose. All four are fixed (Section A.3.1).
- **Lost RSTs under packet loss.** With 10% loss, a client's RST can be dropped, leaving the server holding a half-open socket and rejecting the reconnect with `GAME_FULL`. TCP keepalive with short timers fixed this.
- **Wireshark interpretation.** Keep-alive replies look exactly like duplicate ACKs (frame 315), and because the game sends so little data there were only four duplicate ACKs, all #1. I had expected to see fast retransmit; understanding why it never happened (too few segments in flight) taught me more about TCP's loss recovery than a bulk transfer would have.

### What could be improved

- **Reconnect identity.** Today the next connection during the grace period gets the held seat, whoever it is. A session token issued in `WELCOME` and presented on reconnect would bind the seat to the right player. I kept the seat-based approach because the assignment's relaunch command has no ID flag, but a token is the correct design.
- **Prompt handling after a resume.** In the test, Player 2's original prompt stayed open underneath the disconnect and resume messages, and the first entry after the resume was blank and rejected. Reprinting the prompt for a player who is still owed a choice after `STATE_RESUME` would make this clearer.
- **Console polish.** The server prints "Both players connected, match starting." before "Player 2 connected from …", and prints "Player 1 connected from …" after the `STATE_RESUME` line, because `on_connect()` does its work before `main()` logs the connection. The round 5 table is labelled "(SUDDEN DEATH)" because the `sudden_death` flag is true from round 5 on, though round 5 is still regulation. Both are cosmetic.
- **Per-client send queues** with writer threads, so a slow client can never stall the lock (Section B.1).
- **Scale:** multiple game rooms instead of one global `GameState`, and `selectors` or `asyncio` if the server ever had to handle many concurrent matches.
- **Persistence:** game state lives only in server memory, so a server restart loses every match. Writing state to disk at each kick would allow recovery.
- **Configurability:** a CLI flag for the grace period instead of the `GRACE_PERIOD_SECONDS` constant.
- **Automated tests in the repo** for framing, kick resolution and disconnect/reconnect paths, so regressions like the lock deadlock are caught without a manual CML run.
- **Application-level heartbeats**, so a client also notices a dead server quickly (keepalive is only enabled on the server side).
- **TLS**, since every choice currently crosses the network in plaintext JSON, as the retransmission screenshot shows.
