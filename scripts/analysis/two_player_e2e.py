"""Two players, end to end, on throwaway copies: a test kiosk (mock mode, the
recorder's real POST path) and a test Open-Birdie game. Nothing here touches the
user's kiosk (8080), games (8222/8230, 921/930) or data.

usage: e2e.py KIOSK_REPO GAME_REPO [--course FILE.json]
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

KIOSK_PORT, GAME_PORT, OC_PORT = 8190, 8394, 9394
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def http(method, url, body=None, timeout=6):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            raw = reply.read()
            return reply.status, (
                json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode("utf-8", "replace")
            )
    except urllib.error.HTTPError as error:
        raw = error.read()
        return error.code, (
            json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode("utf-8", "replace")
        )


def wait_http(url, seconds=60):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2).read()
            return True
        except Exception:
            time.sleep(0.5)
    return False


def wait_for(fn, seconds=10, every=0.2):
    deadline = time.time() + seconds
    value = None
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(every)
    return value


class SocketIO:
    """Engine.IO v4 long polling: enough to emit events and read what comes back.

    One reader thread keeps the long poll open (an abandoned poll loses packets).
    """

    def __init__(self, base):
        import threading

        self.base = f"{base}/socket.io/?EIO=4&transport=polling"
        text = urllib.request.urlopen(self.base, timeout=5).read().decode()
        self.sid = json.loads(text[1:])["sid"]
        self._post("40")
        self.events = []
        self.lock = threading.Lock()
        self.alive = True
        threading.Thread(target=self._read, daemon=True).start()

    def _post(self, body):
        request = urllib.request.Request(
            f"{self.base}&sid={self.sid}",
            data=body.encode(),
            method="POST",
            headers={"Content-Type": "text/plain;charset=UTF-8"},
        )
        urllib.request.urlopen(request, timeout=5).read()

    def _read(self):
        while self.alive:
            try:
                text = (
                    urllib.request.urlopen(f"{self.base}&sid={self.sid}", timeout=40)
                    .read()
                    .decode()
                )
            except Exception:
                time.sleep(0.2)
                continue
            for packet in text.split("\x1e"):
                if packet == "2":
                    self._post("3")
                elif packet.startswith("42"):
                    with self.lock:
                        self.events.append(json.loads(packet[2:]))

    def emit(self, event, data=None):
        self._post("42" + json.dumps([event] if data is None else [event, data]))

    def last(self, name, seconds=6):
        deadline = time.time() + seconds
        while time.time() < deadline:
            with self.lock:
                hits = [e for e in self.events if e[0] == name]
            if hits:
                return hits[-1][1] if len(hits[-1]) > 1 else None
            time.sleep(0.05)
        return None

    def clear(self):
        with self.lock:
            self.events.clear()


def main():
    kiosk_repo, game_repo = Path(sys.argv[1]), Path(sys.argv[2])
    course = Path(sys.argv[sys.argv.index("--course") + 1]) if "--course" in sys.argv else None
    root = Path(tempfile.mkdtemp(prefix="two-player-"))
    home, cwd, data = root / "home", root / "kiosk", root / "game-data"
    for folder in (home, cwd / "config", data / "courses"):
        folder.mkdir(parents=True)
    (cwd / "config" / "sim.json").write_text(
        json.dumps(
            {
                "connectors": [
                    {"type": "gspro", "enabled": True, "host": "127.0.0.1", "port": OC_PORT}
                ]
            }
        )
    )
    if course:
        shutil.copy(course, data / "courses" / course.name)
    # The kiosk starts as on the Pi: Morgan active, Taylor on the roster.
    (home / "profiles.json").write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "a" * 32,
                        "name": "Morgan",
                        "created_at": "2026-10-31T22:09:29Z",
                        "settings": {},
                    },
                    {
                        "id": "b" * 32,
                        "name": "Taylor",
                        "created_at": "2026-11-28T19:26:00Z",
                        "settings": {},
                    },
                ],
                "active_profile_id": "a" * 32,
            }
        )
    )
    # Morgan's shots from before the game knew players.
    (data / "bag.json").write_text(
        json.dumps(
            {
                "version": 1,
                "shots": [
                    {
                        "club": "DR",
                        "speedMph": 149,
                        "vla": 13,
                        "hla": 0,
                        "totalSpin": 2600,
                        "spinAxis": 0,
                        "at": 1795000000000,
                        "clubName": "DR",
                    }
                ],
            }
        )
    )
    procs = []
    logs = {}

    def start(name, argv, env, where):
        logs[name] = open(root / f"{name}.log", "w")
        procs.append(
            subprocess.Popen(
                argv,
                cwd=where,
                env={**os.environ, **env},
                stdout=logs[name],
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        )

    try:
        start(
            "game",
            ["node", "server.js"],
            {
                "BIRDIE_DATA_DIR": str(data),
                "BIRDIE_PORT": str(GAME_PORT),
                "BIRDIE_OC_PORT": str(OC_PORT),
                "BIRDIE_NO_WATCH": "1",
                "BIRDIE_HOST": "127.0.0.1",
                "BIRDIE_SKY_PREFETCH": "0",
            },
            game_repo,
        )
        check("game answers", wait_http(f"http://127.0.0.1:{GAME_PORT}/api/state", 60))
        start(
            "kiosk",
            [
                "uv",
                "run",
                "--project",
                str(kiosk_repo),
                "openflight-server",
                "--mock",
                "--sim",
                "--calculated-spin",
                "--spin-model",
                "club-anchored",
                "--web-port",
                str(KIOSK_PORT),
                "--host",
                "127.0.0.1",
                "--log-dir",
                str(root / "sessions"),
            ],
            {
                "HOME": str(home),
                "OPENFLIGHT_PROFILES_PATH": str(home / "profiles.json"),
                "UV_CACHE_DIR": str(Path.home() / ".cache" / "uv"),
                "OPENFLIGHT_NO_BROWSER": "1",
            },
            cwd,
        )
        check("kiosk answers", wait_http(f"http://127.0.0.1:{KIOSK_PORT}/api/club", 90))
        kiosk, game = f"http://127.0.0.1:{KIOSK_PORT}", f"http://127.0.0.1:{GAME_PORT}"
        sock = SocketIO(kiosk)

        def game_state():
            return http("GET", f"{game}/api/state")[1]

        def roster():
            return http("GET", f"{game}/api/leagues")[1]

        def game_player():
            state = roster()  # /api/state says nothing of the player until a course is loaded
            return next(
                (
                    p["name"]
                    for p in state.get("players", [])
                    if p["id"] == state.get("activePlayerId")
                ),
                None,
            )

        def profiles():
            sock.clear()
            sock.emit("get_profiles")
            snap = sock.last("profiles")
            active = next(
                p["name"] for p in snap["profiles"] if p["id"] == snap["active_profile_id"]
            )
            return snap, active

        def set_profile(name):
            snap, _ = profiles()
            match = next((p for p in snap["profiles"] if p["name"] == name), None)
            if match is None:
                sock.emit("add_profile", {"name": name})
            else:
                sock.emit("set_active_profile", {"profile_id": match["id"]})

        def hit(ball_mph, vla=14.0, hla=0.5):
            return http(
                "POST",
                f"{kiosk}/api/shots/measured",
                {
                    "ball_speed_mph": ball_mph,
                    "launch_angle_vertical": vla,
                    "launch_angle_horizontal": hla,
                    "horizontal_coherence": 0.95,
                },
            )

        # 1. the kiosk's first profile becomes Morgan; the game hears it and Morgan owns the bag
        snap, active = profiles()
        check(
            "kiosk starts on Morgan with Taylor on its roster",
            active == "Morgan" and [p["name"] for p in snap["profiles"]] == ["Morgan", "Taylor"],
            active,
        )
        check(
            "game connected to the kiosk",
            wait_for(lambda: "launch monitor connected" in (root / "game.log").read_text(), 20),
        )
        check(
            "game follows the kiosk's player at connect (Morgan)",
            wait_for(lambda: game_player() == "Morgan", 15),
            str(game_player()),
        )
        status, reply = hit(151.0)
        check("Morgan's shot accepted by the kiosk", status == 201, f"{status} {reply}")
        # 2. switch to Taylor on the kiosk
        set_profile("Taylor")
        check(
            "game follows the kiosk to Taylor",
            wait_for(lambda: game_player() == "Taylor", 15),
            str(game_player()),
        )
        names = [p["name"] for p in roster().get("players", [])]
        check("game roster is Morgan then Taylor", names == ["Morgan", "Taylor"], str(names))
        for speed in (128.0, 131.0, 126.5):
            status, reply = hit(speed, vla=15.0)
            check(f"Taylor's {speed} mph shot accepted", status == 201, f"{status} {reply}")
            time.sleep(1.2)
        # 3. switch back in the GAME; the kiosk follows
        morgan_id = next(p["id"] for p in roster()["players"] if p["name"] == "Morgan")
        status, reply = http("POST", f"{game}/api/players/active", {"id": morgan_id})
        check(
            "game switches to Morgan by its own API", status == 200, f"{status} {str(reply)[:120]}"
        )
        check(
            "kiosk follows the game back to Morgan",
            wait_for(lambda: profiles()[1] == "Morgan", 15),
            profiles()[1],
        )
        time.sleep(6.5)  # a heartbeat or two: nothing may flip back
        check(
            "no ping-pong: both still on Morgan",
            profiles()[1] == "Morgan" and game_player() == "Morgan",
            f"kiosk {profiles()[1]}, game {game_player()}",
        )
        status, reply = hit(153.0)
        check("Morgan's second shot accepted", status == 201, f"{status} {reply}")
        time.sleep(2.0)
        # 4. what was recorded where
        log = next((root / "sessions").glob("session_*.jsonl"))
        shots = [
            json.loads(line) for line in log.read_text().splitlines() if '"shot_detected"' in line
        ]
        by = [(s.get("profile_name"), round(s["ball_speed_mph"], 1)) for s in shots]
        check(
            "kiosk log attributes each shot to its player",
            by
            == [
                ("Morgan", 151.0),
                ("Taylor", 128.0),
                ("Taylor", 131.0),
                ("Taylor", 126.5),
                ("Morgan", 153.0),
            ],
            str(by),
        )
        sends = [json.loads(line) for line in log.read_text().splitlines() if '"sim_send"' in line]
        check("every shot was sent to the game once", len(sends) == 5, f"{len(sends)} sends")
        print("game data files:", sorted(p.name for p in data.iterdir()))
        bags = {
            name: [shot["speedMph"] for shot in json.loads((data / name).read_text())["shots"]]
            for name in sorted(p.name for p in data.glob("bag*.json"))
            if not name.endswith(".tmp")
        }
        print("  bags:", bags)
        check(
            "Morgan keeps bag.json and gets only his own new shots",
            bags.get("bag.json") == [149, 151, 153],
            str(bags.get("bag.json")),
        )
        others = [speeds for name, speeds in bags.items() if name != "bag.json"]
        check(
            "Taylor has a bag of her own with only her shots",
            others == [[128, 131, 126.5]],
            str(others),
        )
        # 5. the game restarts: the kiosk's club and player must survive its greeting
        club_before = http("GET", f"{kiosk}/api/club")[1].get("club")
        set_profile("Taylor")
        wait_for(lambda: game_player() == "Taylor", 10)
        os.killpg(procs[0].pid, signal.SIGTERM)
        time.sleep(1.5)
        start(
            "game2",
            ["node", "server.js"],
            {
                "BIRDIE_DATA_DIR": str(data),
                "BIRDIE_PORT": str(GAME_PORT),
                "BIRDIE_OC_PORT": str(OC_PORT),
                "BIRDIE_NO_WATCH": "1",
                "BIRDIE_HOST": "127.0.0.1",
                "BIRDIE_SKY_PREFETCH": "0",
            },
            game_repo,
        )
        check("game restarted", wait_http(f"http://127.0.0.1:{GAME_PORT}/api/state", 60))
        check(
            "kiosk reconnects to the restarted game",
            wait_for(lambda: "launch monitor connected" in (root / "game2.log").read_text(), 30),
        )
        time.sleep(3.0)
        check(
            "after a game restart the kiosk still has its club",
            http("GET", f"{kiosk}/api/club")[1].get("club") == club_before,
            f"{club_before} -> {http('GET', f'{kiosk}/api/club')[1].get('club')}",
        )
        check(
            "after a game restart both are still on Taylor",
            profiles()[1] == "Taylor" and game_player() == "Taylor",
            f"kiosk {profiles()[1]}, game {game_player()}",
        )
        print("game state player:", game_state().get("player"))
        tail = (root / "game.log").read_text().splitlines()[-25:]
        print("--- game log tail\n" + "\n".join(tail))
        ktail = [
            l
            for l in (root / "kiosk.log").read_text().splitlines()
            if "[sim]" in l or "player" in l.lower()
        ][-25:]
        print("--- kiosk sim lines\n" + "\n".join(l[-200:] for l in ktail))
    finally:
        for proc in procs:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass  # already gone
        time.sleep(1.0)
        for handle in logs.values():
            handle.close()
        print("logs in", root)
    failed = [c for c in checks if not c[1]]
    print(f"\n{len(checks) - len(failed)} of {len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
