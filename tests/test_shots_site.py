"""The finished shot history on its way to the player's private website."""

import gzip
import io
import json
import logging
import os
import threading
import urllib.error

import pytest

from openflight import server as server_module, shots_site
from openflight.cloud_shots import token_sha256
from openflight.profiles import ProfileStore
from openflight.shot_corrections import ShotCorrections, shot_corrections_path

TOKEN = "t" * 43
CONFIG = shots_site.SiteConfig("https://shots.example", TOKEN)
ROSTER = {
    "profiles": [
        {
            "id": "p1",
            "name": "Morgan",
            "created_at": "2026-12-01",
            "settings": {"x": 1, "bag": ["driver"]},
        }
    ],
    "active_profile_id": "p1",
}


def row(shot_id, **extra):
    return {"id": shot_id, "source": "measured", "deleted": False, "ball_speed_mph": 101.3, **extra}


def content(*shots, active="p1"):
    return {
        "version": 1,
        "shots": list(shots),
        "profiles": [],
        "active_profile_id": active,
        "practice": {},
    }


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def refusal(code, text=b'{"error":"no"}'):
    return urllib.error.HTTPError("https://shots.example/api/upload", code, "no", {}, Reply(text))


class TestConfig:
    def test_no_file_means_off(self, tmp_path):
        assert shots_site.SiteConfig.load(tmp_path / "none.json") is None
        assert shots_site.start_from_config(dict, tmp_path / "none.json") is None

    def test_saved_for_this_user_only_and_never_replaced(self, tmp_path):
        path = tmp_path / "config" / "shots-site.json"
        CONFIG.save(path)

        assert shots_site.SiteConfig.load(path) == CONFIG
        assert os.stat(path).st_mode & 0o777 == 0o600
        with pytest.raises(FileExistsError):
            CONFIG.save(path)

    @pytest.mark.parametrize(
        "raw",
        [
            "{",
            "[]",
            "{}",
            json.dumps({"url": "http://shots.example", "upload_token": TOKEN}),
            json.dumps({"url": "shots.example", "upload_token": TOKEN}),
            json.dumps({"url": "https://shots.example", "upload_token": "short"}),
        ],
    )
    def test_a_bad_file_turns_it_off_and_says_so(self, tmp_path, caplog, raw):
        path = tmp_path / "shots-site.json"
        path.write_text(raw)

        assert shots_site.start_from_config(dict, path) is None
        assert "not usable" in caplog.text
        assert TOKEN not in caplog.text

    def test_the_token_is_not_in_its_repr(self):
        assert TOKEN not in repr(CONFIG)


class TestContent:
    def test_leaves_out_simulated_and_deleted_shots_and_changes_no_number(self):
        history = {
            "shots": [row("a"), row("b", source="simulated"), row("c", deleted=True)],
            "sessions": [{"id": "s"}],
        }
        practice = {"p1": [{"id": "r", "kind": "wedge_ball", "data": {}}]}

        made = shots_site.site_content(history, ROSTER, practice.get)

        assert made["shots"] == [row("a")]
        assert made["practice"] == practice
        assert made["active_profile_id"] == "p1"
        assert made["profiles"] == [
            {
                "id": "p1",
                "name": "Morgan",
                "created_at": "2026-12-01",
                "settings": {"bag": ["driver"]},
            }
        ]
        assert "sessions" not in made

    def test_a_monitor_with_no_shots_does_not_empty_the_website(self):
        assert shots_site.site_content({"shots": []}, ROSTER, lambda _id: []) is None

    def test_deleting_the_last_shot_does(self):
        made = shots_site.site_content({"shots": [row("a", deleted=True)]}, ROSTER, lambda _id: [])
        assert made["shots"] == []


class TestSend:
    def test_puts_gzipped_json_with_the_token(self):
        sent = []

        def opener(request, timeout):
            sent.append(request)
            assert timeout == shots_site.TIMEOUT_S
            return Reply(b"{}")

        shots_site.send(CONFIG, content(row("a")), opener=opener)

        [request] = sent
        assert request.get_method() == "PUT"
        assert request.full_url == "https://shots.example/api/upload"
        assert request.get_header("Authorization") == f"Bearer {TOKEN}"
        assert json.loads(gzip.decompress(request.data)) == content(row("a"))

    @pytest.mark.parametrize("code", [400, 413])
    def test_content_the_website_refuses_is_not_worth_sending_again(self, code):
        def opener(*_args, **_kwargs):
            raise refusal(code)

        with pytest.raises(shots_site.NotTaken):
            shots_site.send(CONFIG, content(), opener=opener)

    @pytest.mark.parametrize(
        "error",
        [refusal(401), refusal(404), refusal(503), urllib.error.URLError("down"), TimeoutError()],
    )
    def test_everything_else_may_work_later(self, error):
        def opener(*_args, **_kwargs):
            raise error

        with pytest.raises(shots_site.NotReached) as raised:
            shots_site.send(CONFIG, content(), opener=opener)
        assert TOKEN not in str(raised.value)

    def test_does_not_send_more_than_the_website_takes(self, monkeypatch):
        monkeypatch.setattr(shots_site, "MAX_UPLOAD_BYTES", 10)
        with pytest.raises(shots_site.NotTaken):
            shots_site.send(CONFIG, content(), opener=lambda *a, **k: pytest.fail("sent"))


class TestSignInLink:
    def test_asks_with_the_token_and_puts_the_code_after_the_hash(self):
        asked = []

        def opener(request, timeout):
            asked.append(request)
            assert timeout == shots_site.CODE_TIMEOUT_S
            return Reply(b'{"code": "phone.1.a&b"}')

        link = shots_site.sign_in_link(CONFIG, opener=opener)

        assert link == "https://shots.example/#phone=phone.1.a%26b"
        [request] = asked
        assert (request.get_method(), request.full_url) == (
            "POST",
            "https://shots.example/api/code",
        )
        assert request.get_header("Authorization") == f"Bearer {TOKEN}"

    @pytest.mark.parametrize("answer", [b"", b"<html>", b"[]", b"{}"])
    def test_an_answer_without_a_code_is_no_link(self, answer):
        with pytest.raises(shots_site.NotReached):
            shots_site.sign_in_link(CONFIG, opener=lambda *_a, **_k: Reply(answer))

    @pytest.mark.parametrize("error", [refusal(401), refusal(405), TimeoutError()])
    def test_an_older_website_or_no_network_is_not_reached(self, error):
        def opener(*_args, **_kwargs):
            raise error

        with pytest.raises(shots_site.NotReached) as raised:
            shots_site.sign_in_link(CONFIG, opener=opener)
        assert TOKEN not in str(raised.value)


class Website:
    """Takes what the thread posts; ``fails`` are raised first, one a try."""

    def __init__(self, *fails):
        self.fails = list(fails)
        self.tries = 0
        self.taken = []
        self.arrived = threading.Semaphore(0)

    def __call__(self, config, body):
        self.tries += 1
        if self.fails:
            raise self.fails.pop(0)
        self.taken.append(body)
        self.arrived.release()

    def wait(self):
        assert self.arrived.acquire(timeout=5), "nothing arrived"


@pytest.fixture
def start():
    running = []

    def begin(build, website, **times):
        quick = {"start_delay_s": 0, "settle_s": 0, "retry_s": 0.01, "max_retry_s": 0.02}
        site = shots_site.ShotsSite(CONFIG, build, post=website, **{**quick, **times})
        running.append(site)
        site.start()
        return site

    yield begin
    for site in running:
        site.stop()
        site.join(5)
        assert not site.is_alive()


class TestThread:
    def test_sends_at_the_start_and_after_a_shot(self, start):
        shots, website = [row("a")], Website()
        site = start(lambda: content(*shots), website)
        website.wait()

        shots.append(row("b"))
        site.observe({"type": "reading_accepted"})
        assert not site._changed.is_set()
        site.observe({"type": "shot_detected"})
        website.wait()

        assert [len(body["shots"]) for body in website.taken] == [1, 2]

    def test_sends_only_what_changed(self):
        website, now = Website(), [content(row("a"))]
        site = shots_site.ShotsSite(CONFIG, lambda: now[0], post=website)

        assert site.update() is True
        assert site.update() is False
        now[0] = content(row("a"), active="p2")
        assert site.update() is False  # another player up is not a change on its own
        now[0] = content(row("a", club="7-iron"))
        assert site.update() is True
        now[0] = None
        assert site.update() is False
        assert len(website.taken) == 2

    def test_notices_a_correction_nobody_announced(self, start):
        shots, website = [row("a")], Website()
        start(lambda: content(*shots), website, recheck_s=0.01)
        website.wait()
        shots[0] = row("a", club="pw")
        website.wait()

        assert website.taken[-1]["shots"][0]["club"] == "pw"

    def test_tries_again_until_the_network_is_back(self, start, caplog):
        caplog.set_level(logging.INFO, logger="openflight.shots_site")
        website = Website(*[shots_site.NotReached("no network")] * 4)
        start(lambda: content(row("a")), website)
        website.wait()

        assert website.tries == 5
        assert caplog.text.count("no network") == 1

    def test_outlives_a_history_that_cannot_be_read(self, start):
        website, broken = Website(), [ValueError("bad log")]

        def build():
            if broken:
                raise broken.pop()
            return content(row("a"))

        start(build, website)
        website.wait()

    def test_refused_content_waits_for_a_change(self, caplog):
        now = [content(row("a"))]
        website = Website(shots_site.NotTaken("HTTP 400"))
        site = shots_site.ShotsSite(CONFIG, lambda: now[0], post=website)

        assert site.update() is False
        assert site.update() is False
        assert website.tries == 1
        assert "did not take" in caplog.text
        now[0] = content(row("a"), row("b"))
        assert site.update() is True


class TestServer:
    """The monitor's side of it: what goes, and what makes it go."""

    @pytest.fixture
    def monitor(self, tmp_path, monkeypatch):
        store = ProfileStore(tmp_path / "profiles.json")
        monkeypatch.setattr(server_module, "get_profile_store", lambda: store)
        monkeypatch.setattr(
            server_module, "load_history", lambda *a, **k: {"shots": [row("a"), row("b")]}
        )
        monkeypatch.setattr(server_module, "site_uploader", _Uploader())
        return store

    def test_sends_the_corrected_history(self, monitor):
        ShotCorrections(shot_corrections_path(monitor.path)).set_club("a", "pw")

        made = server_module._shots_site_content()

        assert [shot.get("club") for shot in made["shots"]] == ["pw", None]
        assert made["profiles"][0]["id"] == monitor.get_active().id
        assert made["practice"] == {monitor.get_active().id: []}

    def test_matches_what_the_monitor_shows(self, monitor):
        shown = server_module.app.test_client().get("/api/history").get_json()["shots"]
        assert server_module._shots_site_content()["shots"] == shown

    def test_a_practice_record_and_a_new_player_are_changes(self, monitor):
        uploader = server_module.site_uploader
        player = monitor.get_active().id
        reply = server_module.app.test_client().post(
            f"/api/practice/{player}", json={"kind": "wedge_ball", "data": {}}
        )
        assert reply.status_code == 201
        assert uploader.changes == 1

        server_module.handle_add_profile({"name": "Taylor"})
        assert uploader.changes == 2

    def test_a_deletion_is_a_change(self, monitor, monkeypatch):
        monkeypatch.setattr(server_module, "_delete_session_row", lambda _timestamp: True)
        monkeypatch.setattr(server_module, "_session_state_payload", dict)

        server_module.apply_delete_shot({"timestamp": "2026-12-20T10:00:00"})

        assert server_module.site_uploader.changes == 1

    def test_nothing_happens_when_no_website_is_linked(self, monitor, monkeypatch):
        monkeypatch.setattr(server_module, "site_uploader", None)
        server_module._shots_site_changed()


class _Uploader:
    changes = 0

    def changed(self):
        self.changes += 1


class TestCommands:
    @pytest.fixture(autouse=True)
    def config_path(self, tmp_path, monkeypatch):
        path = tmp_path / "shots-site.json"
        monkeypatch.setattr(shots_site, "CONFIG_PATH", path)
        return path

    def test_link_prints_the_hash_and_never_the_token(self, config_path, capsys):
        assert shots_site.main(["link", "--url", "https://shots.example/"]) == 0

        token = json.loads(config_path.read_text())["upload_token"]
        printed = capsys.readouterr().out
        assert f"UPLOAD_TOKEN_SHA256={token_sha256(token)}" in printed
        assert token not in printed

        assert shots_site.main(["link", "--url", "https://shots.example"]) == 1
        assert json.loads(config_path.read_text())["upload_token"] == token

    def test_link_wants_https(self, config_path, capsys):
        assert shots_site.main(["link", "--url", "http://shots.example"]) == 1
        assert not config_path.exists()

    @pytest.mark.parametrize(
        ("answer", "code", "words"),
        [
            (refusal(400), 0, "knows this monitor"),
            (refusal(401), 1, "HTTP 401"),
            (refusal(503), 1, "HTTP 503"),
            (Reply(b"<html>"), 1, "not the shots website"),
        ],
    )
    def test_check(self, capsys, answer, code, words):
        CONFIG.save(shots_site.CONFIG_PATH)

        def opener(*_args, **_kwargs):
            if isinstance(answer, Exception):
                raise answer
            return answer

        assert shots_site._check(opener) == code
        assert words in capsys.readouterr().out

    def test_check_without_a_link(self):
        assert shots_site.main(["check"]) == 1
