"""Penalty Shootout game server.

One thread per connected client (see docs/concurrency_design.md). The main
thread only accepts connections; each worker thread blocks on recv() for its
own client and mutates/broadcasts GameState under a single state_lock.

Stateful reconnection: if a player's connection drops mid-match, the match
stays in memory, that player's seat is marked TEMPORARILY_DISCONNECTED and
held for GRACE_PERIOD_SECONDS. The next client to connect while a seat is
held is re-attached to it, and both players receive a STATE_RESUME. If the
grace period runs out, the absent player forfeits.

Usage:
    python3 server.py -p 8080
"""

import argparse
import socket
import sys
import threading

import protocol

PHASE_WAITING = "WAITING_FOR_PLAYERS"
PHASE_CHOOSING = "CHOOSING"
PHASE_GAME_OVER = "GAME_OVER"

TEMPORARILY_DISCONNECTED = "TEMPORARILY_DISCONNECTED"

ROUNDS_BEFORE_SUDDEN_DEATH = 5
GRACE_PERIOD_SECONDS = 60


class GameState:
    """All state shared between the worker threads, guarded by `lock`."""

    def __init__(self):
        # Re-entrant lock: handle_disconnect() can be reached from code that
        # already holds the lock (a failed send inside process_message()).
        # A plain Lock would deadlock the server there.
        self.lock = threading.RLock()
        self.players = {}  # {player_id: socket} for connected players
        self.disconnected = {}  # {player_id: grace Timer} for TEMPORARILY_DISCONNECTED seats
        self.phase = PHASE_WAITING
        self.round = 0
        self.kick_id = 0
        self.shooter = None
        self.keeper = None
        self.pending = {1: None, 2: None}  # {player_id: direction or None}
        self.scores = {1: 0, 2: 0}
        self.history = []
        self.round_results = []  # kicks resolved so far in the current round


def parse_args():
    parser = argparse.ArgumentParser(
        prog="server.py",
        description="Penalty Shootout game server.",
        epilog="Example: python3 server.py -p 8080",
    )
    parser.add_argument(
        "-p", "--port",
        required=True,
        type=int,
        metavar="PORT",
        help="listening port to bind on 0.0.0.0 (1024-65535)",
    )
    args = parser.parse_args()
    if not (1024 <= args.port <= 65535):
        parser.error(f"port must be in range 1024-65535 (got {args.port})")
    return args


def send_quietly(sock, msg_type, **fields):
    """Send to a player, ignoring a dead socket. That player's own worker
    thread hits the same error on recv() and runs handle_disconnect() for the
    right player, so a send to a dead opponent never takes down the sender."""
    try:
        protocol.send_message(sock, msg_type, **fields)
    except OSError:
        pass


def broadcast(state, msg_type, **fields):
    for sock in list(state.players.values()):
        send_quietly(sock, msg_type, **fields)


def send_kick_start(state, player_id):
    role = "SHOOTER" if player_id == state.shooter else "KEEPER"
    send_quietly(
        state.players[player_id], protocol.KICK_START,
        kick_id=state.kick_id, round=state.round, role=role,
    )


def broadcast_kick_start(state):
    for player_id in list(state.players):
        send_kick_start(state, player_id)


def release_held_seats(state):
    """Cancel every grace-period timer (a match is starting or has ended)."""
    for timer in state.disconnected.values():
        timer.cancel()
    state.disconnected.clear()


def start_match(state):
    release_held_seats(state)
    state.phase = PHASE_CHOOSING
    state.round = 1
    state.kick_id = 1
    state.shooter, state.keeper = 1, 2
    state.pending = {1: None, 2: None}
    state.scores = {1: 0, 2: 0}
    state.history = []
    state.round_results = []
    print("[SERVER] Both players connected, match starting.")
    broadcast_kick_start(state)


def describe_state(state):
    return (f"round {state.round}, kick {state.kick_id}, shooter P{state.shooter}, "
            f"scores P1 {state.scores[1]} - P2 {state.scores[2]}, "
            f"{len(state.history)} completed round(s) in history")


def enable_keepalive(conn):
    """Notice silently dead connections (network drop, or a lost RST under
    packet loss) in about 11s instead of hours: probe after 5s idle, every
    2s, and give up after 3 unanswered probes."""
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    if hasattr(socket, "TCP_KEEPIDLE"):  # Linux
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 5)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 2)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)


def reattach_player(player_id, conn, addr, state):
    """Give a returning player their held seat back and resume the match.
    Caller holds state.lock."""
    state.disconnected.pop(player_id).cancel()
    state.players[player_id] = conn
    print(f"[SERVER] Player {player_id} reconnected from {addr[0]}:{addr[1]}. "
          f"Re-attached new socket to the active session.")
    print(f"[SERVER] Sending STATE_RESUME to both players: {describe_state(state)}")

    for pid, sock in list(state.players.items()):
        send_quietly(
            sock, protocol.STATE_RESUME,
            player_id=pid, reconnected_player=player_id,
            round=state.round, kick_id=state.kick_id,
            shooter=state.shooter, keeper=state.keeper,
            scores=dict(state.scores), history=list(state.history),
        )
    # Only the returning player needs this kick's prompt again. The opponent's
    # prompt (or already locked-in choice) for this kick is still valid.
    send_kick_start(state, player_id)


def on_connect(conn, addr, state):
    """Register a new connection under the lock. Returns the assigned
    player_id, or None if the connection was rejected (game already full)."""
    with state.lock:
        # A match is in progress and a seat is being held: this is the
        # returning player, so give them their old seat back.
        if state.phase == PHASE_CHOOSING and state.disconnected:
            player_id = min(state.disconnected)
            reattach_player(player_id, conn, addr, state)
            return player_id

        if len(state.players) >= 2:
            full = True
            player_id = None
        else:
            full = False
            player_id = 1 if 1 not in state.players else 2
            state.players[player_id] = conn
            send_quietly(conn, protocol.WELCOME, player_id=player_id)
            if len(state.players) == 2:
                start_match(state)

    if full:
        try:
            protocol.send_message(
                conn, protocol.ERROR,
                code=protocol.GAME_FULL, message="Game already has two players.",
            )
        except OSError:
            pass
        conn.close()
        return None
    return player_id


def resolve_kick(state):
    """Called with both players' choices in for the current kick. Must be
    called while holding state.lock."""
    shooter_id, keeper_id = state.shooter, state.keeper
    shot, dive = state.pending[shooter_id], state.pending[keeper_id]
    goal = shot != dive
    if goal:
        state.scores[shooter_id] += 1

    print(f"[SERVER] Kick {state.kick_id}: P{shooter_id} shot {shot}, "
          f"P{keeper_id} dove {dive} -> {'GOAL' if goal else 'SAVE'}")
    broadcast(
        state, protocol.KICK_RESULT,
        kick_id=state.kick_id, shooter=shooter_id, shot=shot, dive=dive,
        goal=goal, scores=dict(state.scores),
    )

    state.round_results.append({"shooter": shooter_id, "goal": goal})
    # Roles swap after every kick, regardless of round completion.
    state.shooter, state.keeper = state.keeper, state.shooter
    state.pending = {1: None, 2: None}

    # A round is two kicks (each player shoots once); only then can we
    # check round/match completion and swap out round_results.
    if len(state.round_results) == 2:
        p1_scored = any(r["shooter"] == 1 and r["goal"] for r in state.round_results)
        p2_scored = any(r["shooter"] == 2 and r["goal"] for r in state.round_results)
        state.history.append({"round": state.round, 1: p1_scored, 2: p2_scored})
        state.round_results = []

        sudden_death = state.round >= ROUNDS_BEFORE_SUDDEN_DEATH
        broadcast(
            state, protocol.SCORE_UPDATE,
            round=state.round, scores=dict(state.scores),
            history=list(state.history), sudden_death=sudden_death,
        )

        if sudden_death and state.scores[1] != state.scores[2]:
            winner = 1 if state.scores[1] > state.scores[2] else 2
            state.phase = PHASE_GAME_OVER
            print(f"[SERVER] Game over: P{winner} wins {state.scores}")
            broadcast(
                state, protocol.GAME_OVER,
                winner=winner, reason="WIN", scores=dict(state.scores),
            )
            return

        state.round += 1

    state.kick_id += 1
    broadcast_kick_start(state)


def handle_choose(player_id, msg, state):
    sock = state.players[player_id]

    if state.phase != PHASE_CHOOSING:
        protocol.send_message(
            sock, protocol.ERROR, code=protocol.NOT_ACCEPTING_CHOICES,
            message="Not currently accepting choices.",
        )
        return

    kick_id = msg.get("kick_id")
    if kick_id != state.kick_id:
        protocol.send_message(
            sock, protocol.ERROR, code=protocol.STALE_KICK,
            message="This kick has already been resolved.",
        )
        return

    if state.pending.get(player_id) is not None:
        protocol.send_message(
            sock, protocol.ERROR, code=protocol.ALREADY_SUBMITTED,
            message="You already locked in a choice for this kick.",
        )
        return

    direction = msg.get("direction")
    if direction not in protocol.DIRECTIONS:
        protocol.send_message(
            sock, protocol.ERROR, code=protocol.INVALID_DIRECTION,
            message=f"direction must be one of {protocol.DIRECTIONS}",
        )
        return

    state.pending[player_id] = direction
    if state.pending[state.shooter] is not None and state.pending[state.keeper] is not None:
        resolve_kick(state)
    else:
        protocol.send_message(sock, protocol.LOCKED_IN, kick_id=kick_id)


def handle_quit(player_id, state):
    if state.phase == PHASE_GAME_OVER:
        return
    state.phase = PHASE_GAME_OVER
    other_id = 2 if player_id == 1 else 1
    other_sock = state.players.get(other_id)
    if other_sock is not None:
        protocol.send_message(
            other_sock, protocol.GAME_OVER,
            winner=other_id, reason="FORFEIT", scores=dict(state.scores),
        )


def process_message(player_id, msg, state):
    msg_type = msg.get("type")
    if msg_type == protocol.CHOOSE:
        handle_choose(player_id, msg, state)
    elif msg_type == protocol.QUIT:
        handle_quit(player_id, state)
    else:
        protocol.send_message(
            state.players[player_id], protocol.ERROR,
            code=protocol.MALFORMED_MESSAGE, message=f"unknown message type '{msg_type}'",
        )


def handle_disconnect(player_id, conn, state, reason):
    with state.lock:
        # Only act if this socket still owns the seat (it may already have
        # been handled, and must never evict a newer, re-attached socket).
        if state.players.get(player_id) is not conn:
            return
        del state.players[player_id]
        try:
            conn.close()
        except OSError:
            pass

        print(f"[SERVER] Player {player_id} disconnected: {reason}")

        if state.phase == PHASE_CHOOSING:
            # Keep the match. Hold this seat for the grace period instead of
            # ending the game. Their choice for the current kick is cleared so
            # they choose again when they return; the opponent's is kept.
            state.pending[player_id] = None
            timer = threading.Timer(GRACE_PERIOD_SECONDS, expire_held_seat, args=(player_id, state))
            timer.daemon = True
            state.disconnected[player_id] = timer
            timer.start()
            print(f"[SERVER] Player {player_id} marked {TEMPORARILY_DISCONNECTED}. "
                  f"Game state preserved in memory for {GRACE_PERIOD_SECONDS}s: "
                  f"{describe_state(state)}")

            other_id = 2 if player_id == 1 else 1
            other_sock = state.players.get(other_id)
            if other_sock is not None:
                send_quietly(
                    other_sock, protocol.OPPONENT_DISCONNECTED,
                    player_id=player_id, grace_seconds=GRACE_PERIOD_SECONDS,
                )
                print(f"[SERVER] Notified Player {other_id} (OPPONENT_DISCONNECTED).")
        # If phase was WAITING_FOR_PLAYERS, the slot is simply freed.
        # If phase was already GAME_OVER, there is nothing left to do.


def expire_held_seat(player_id, state):
    """Runs when a grace period ends without the player returning."""
    with state.lock:
        # threading.Timer runs this function on its own thread, so this checks
        # that we are still the live timer for this seat (not one that was
        # cancelled by a reconnect or a new match).
        if state.disconnected.get(player_id) is not threading.current_thread():
            return
        del state.disconnected[player_id]
        if state.phase != PHASE_CHOOSING:
            return

        state.phase = PHASE_GAME_OVER
        release_held_seats(state)
        winner = 2 if player_id == 1 else 1
        print(f"[SERVER] Player {player_id} did not reconnect within "
              f"{GRACE_PERIOD_SECONDS}s. Player {winner} wins by forfeit.")
        broadcast(
            state, protocol.GAME_OVER,
            winner=winner, reason="FORFEIT", scores=dict(state.scores),
        )


def handle_client(conn, player_id, state):
    reader = protocol.MessageReader(conn)
    while True:
        try:
            messages = reader.read_messages()
        except protocol.ConnectionClosed:
            handle_disconnect(player_id, conn, state, "connection closed by peer (FIN, recv() returned 0 bytes)")
            return
        except OSError as exc:
            # ConnectionResetError (RST), BrokenPipeError, TimeoutError (keepalive gave up), ...
            handle_disconnect(player_id, conn, state, f"caught {type(exc).__name__}: {exc}")
            return
        except protocol.ProtocolError as exc:
            with state.lock:
                try:
                    protocol.send_message(
                        conn, protocol.ERROR,
                        code=protocol.MALFORMED_MESSAGE, message=str(exc),
                    )
                except OSError as send_exc:
                    handle_disconnect(player_id, conn, state, f"caught {type(send_exc).__name__}: {send_exc}")
                    return
            continue

        for msg in messages:
            with state.lock:
                try:
                    process_message(player_id, msg, state)
                except OSError as exc:
                    handle_disconnect(player_id, conn, state, f"caught {type(exc).__name__}: {exc}")
                    return


def main():
    args = parse_args()

    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind(("0.0.0.0", args.port))
    server_sock.listen()
    print(f"[SERVER] Listening on 0.0.0.0:{args.port}")

    state = GameState()
    try:
        while True:
            conn, addr = server_sock.accept()
            enable_keepalive(conn)
            player_id = on_connect(conn, addr, state)
            if player_id is None:
                print(f"[SERVER] Rejected connection from {addr}: game full")
                continue
            print(f"[SERVER] Player {player_id} connected from {addr}")
            threading.Thread(
                target=handle_client, args=(conn, player_id, state), daemon=True,
            ).start()
    except KeyboardInterrupt:
        print("\n[SERVER] Shutting down.")
    finally:
        server_sock.close()
        sys.exit(0)


if __name__ == "__main__":
    main()