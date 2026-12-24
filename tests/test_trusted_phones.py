"""Friends follow along and pick club and player; the rest is the owner's."""

import json
import stat

import pytest
from phones import OWN_SCREEN

from openflight import server as server_module, shots_site
from openflight.trusted_phones import (
    ACCESS,
    CODE_LIFETIME_S,
    COOKIE_NAME,
    MAX_PHONES,
    MAX_WRONG_TRIES,
    READING_METHODS,
    Access,
    GuardedSocketIO,
    TrustedPhones,
    access_for_route,
)

ELSEWHERE = {"X-Forwarded-For": "100.64.0.5"}
OWNER_EVENTS = [
    name for name, needs in ACCESS.items() if needs is Access.OWNER and not name.startswith("POST")
]


def closed_routes(*levels):
    return [
        tuple(name.split(" ")) for name, needs in ACCESS.items() if needs in levels and " " in name
    ]


def registered_events():
    return {
        name for handlers in server_module.socketio.server.handlers.values() for name in handlers
    }


def registered_routes():
    return {
        f"{method} {rule.rule}": rule
        for rule in server_module.app.url_map.iter_rules()
        for method in rule.methods
    }


# --- the table ------------------------------------------------------------------------------


def test_every_socket_event_is_classified():
    assert registered_events() == {name for name in ACCESS if " " not in name}


def test_every_route_that_changes_something_is_classified():
    changing = {name for name in registered_routes() if name.split(" ")[0] not in READING_METHODS}

    assert changing <= set(ACCESS)
    assert {name for name in ACCESS if " " in name} <= set(registered_routes())


def test_what_nobody_classified_is_the_owners():
    assert access_for_route("POST", "/api/new") is Access.OWNER
    assert access_for_route("GET", "/api/new") is Access.FRIEND


def test_a_new_event_nobody_classified_is_refused_to_friends(phones, monkeypatch):
    ran = []
    monkeypatch.setitem(
        server_module.socketio.server.handlers, "/", {**server_module.socketio.server.handlers["/"]}
    )
    assert isinstance(server_module.socketio, GuardedSocketIO)
    server_module.socketio.on("brand_new")(lambda: ran.append(True))
    friend, own = phones(), phones(OWN_SCREEN)

    friend.emit("brand_new")
    assert ran == []
    own.emit("brand_new")
    assert ran == [True]


# --- a friend -------------------------------------------------------------------------------


@pytest.mark.parametrize("event", OWNER_EVENTS)
def test_a_friend_is_refused_and_nothing_changes(phones, monkeypatch, event):
    friend = phones()
    roster = server_module.get_profile_store()
    taylor = roster.add("Taylor")
    roster.add("Morgan")
    before = (roster.snapshot(), dict(server_module.radar_config), server_module.debug_mode)
    friend.heard("")
    monkeypatch.setattr(
        server_module.threading, "Thread", lambda *a, **k: pytest.fail("started work")
    )

    answer = friend.emit(
        event, {"profile_id": taylor.id, "name": "X", "min_speed": 99}, callback=True
    )

    assert answer["ok"] is False and answer["reason"] == "not_allowed"
    got = friend.socket.get_received()
    assert [(one["name"], one["args"]) for one in got] == [("not_allowed", [{"event": event}])]
    after = (roster.snapshot(), dict(server_module.radar_config), server_module.debug_mode)
    assert after == before


def test_only_the_one_who_asked_hears_the_refusal(phones):
    friend, other = phones(), phones("192.168.1.51")
    friend.emit("clear_session", {})
    assert friend.heard("not_allowed") == [{"event": "clear_session"}]
    assert other.heard("not_allowed") == []


@pytest.mark.parametrize("caller", ["a phone", "through a local proxy"])
@pytest.mark.parametrize("method, rule", closed_routes(Access.OWNER, Access.DEVICE))
def test_a_friend_is_refused_over_http(phones, method, rule, caller):
    proxied = caller != "a phone"
    client = phones(OWN_SCREEN if proxied else "192.168.1.50", connect=False).http

    response = client.open(rule, method=method, json={}, headers=ELSEWHERE if proxied else {})

    assert response.status_code == 403
    assert response.get_json()["reason"] == "not_allowed"


def test_a_friend_follows_and_picks_club_and_player(phones, monkeypatch):
    monkeypatch.setattr(server_module, "monitor", server_module.MockLaunchMonitor())
    friend = phones()
    morgan = server_module.get_profile_store().add("Morgan")
    assert friend.heard("access") == [{"owner": False}]

    friend.emit("set_club", {"club": "7-iron"})
    assert friend.heard("club_changed") == [{"club": "7-iron"}]
    assert friend.http.post("/api/club", json={"club": "pw"}).status_code == 200
    friend.emit("add_profile", {"name": "Parker"})
    assert server_module.get_profile_store().get_active().name == "Parker"
    friend.emit("set_active_profile", {"profile_id": morgan.id})
    assert server_module.get_profile_store().get_active().name == "Morgan"
    friend.emit("get_session")
    assert friend.heard("session_state")
    assert friend.http.get("/api/rig-setup").status_code == 200


def test_a_friend_saves_practice_but_takes_nothing_out(phones):
    friend, own = phones(connect=False), phones(OWN_SCREEN, connect=False)
    url = f"/api/practice/{server_module.get_profile_store().get_active().id}"
    ball = friend.http.post(url, json={"kind": "wedge_ball", "data": {"club": "pw"}})
    assert ball.status_code == 201
    undo = {"kind": "wedge_reset", "data": {"removes": ball.get_json()["id"]}}

    refused = friend.http.post(url, json=undo)

    assert (refused.status_code, refused.get_json()["reason"]) == (403, "not_allowed")
    assert len(own.http.get(url).get_json()["records"]) == 1
    assert own.http.post(url, json=undo).status_code == 201


def test_the_monitors_own_screen_is_the_owner(phones):
    own = phones(OWN_SCREEN)
    assert own.heard("access") == [{"owner": True}]
    own.emit("clear_session", {})
    assert len(own.heard("session_cleared")) == 1


# --- pairing --------------------------------------------------------------------------------


def pair(phones, address="192.168.1.60"):
    code = phones(OWN_SCREEN, connect=False).http.post("/api/my-phone/code").get_json()["code"]
    phone = phones(address, connect=False)
    response = phone.http.post("/api/my-phone", json={"code": code})
    assert response.status_code == 200
    return phone, code, response


def test_a_paired_phone_is_the_owner_and_a_friend_still_is_not(phones):
    phone, code, response = pair(phones)

    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie
    assert "Secure" not in cookie
    phone.connect()
    assert phone.heard("access") == [{"owner": True}]
    phone.emit("clear_session", {})
    assert len(phone.heard("session_cleared")) == 1
    assert phone.http.post("/api/rig-setup", json={"net_enabled": False}).status_code != 403

    friend = phones(connect=False)
    again = friend.http.post("/api/my-phone", json={"code": code})
    assert (again.status_code, again.get_json()["reason"]) == (403, "bad_code")
    assert "Set-Cookie" not in again.headers


def test_what_an_owner_changes_in_a_test_never_reaches_the_real_settings(phones, tmp_path):
    own = phones(OWN_SCREEN, connect=False)

    assert own.http.post("/api/rig-setup", json={"net_enabled": False}).status_code == 200

    saved = tmp_path / "home" / ".config" / "openflight" / "rig-setups.json"
    assert '"net_enabled": false' in saved.read_text()


def test_a_paired_phone_is_still_not_the_recorder_nor_the_monitors_screen(phones):
    phone, _code, _response = pair(phones)

    for method, rule in closed_routes(Access.DEVICE):
        assert phone.http.open(rule, method=method, json={}).status_code == 403, rule


class _Site:
    """A linked website, as far as the server looks at it."""

    config = shots_site.SiteConfig("https://shots.example", "t" * 43)

    def changed(self):
        pass


LINK = "https://shots.example/#phone=abc"


def test_the_owners_phone_gets_a_link_to_the_website_and_a_friend_does_not(phones, monkeypatch):
    monkeypatch.setattr(server_module, "site_uploader", _Site())
    monkeypatch.setattr(shots_site, "sign_in_link", lambda _config: LINK)
    phone, _code, _response = pair(phones)
    friend = phones()

    answer = phone.http.post("/api/my-phone/site")
    assert answer.get_json() == {"url": LINK}
    assert answer.headers["Cache-Control"] == "no-store"
    assert friend.http.post("/api/my-phone/site").status_code == 403

    phone.connect()
    assert phone.heard("access") == [{"owner": True, "site": True}]
    assert friend.heard("access") == [{"owner": False}]


def test_no_website_or_no_internet_leaves_the_phone_paired(phones, monkeypatch, caplog):
    monkeypatch.setattr(server_module, "site_uploader", None)
    phone, _code, _response = pair(phones)
    assert phone.http.post("/api/my-phone/site").status_code == 404

    def down(_config):
        raise shots_site.NotReached("down")

    monkeypatch.setattr(server_module, "site_uploader", _Site())
    monkeypatch.setattr(shots_site, "sign_in_link", down)
    answer = phone.http.post("/api/my-phone/site")
    assert (answer.status_code, answer.get_json()["reason"]) == (502, "unreachable")
    assert "t" * 43 not in caplog.text
    assert phone.connect().heard("access") == [{"owner": True, "site": True}]


def test_forgetting_all_phones_reaches_a_phone_that_is_connected(phones):
    phone, _code, _response = pair(phones)
    phone.connect()
    friend, own = phones(), phones(OWN_SCREEN)
    for one in (phone, friend, own):
        one.heard("access")
    assert own.http.get("/api/my-phone").get_json() == {"count": 1}

    assert own.http.delete("/api/my-phone").get_json() == {"count": 0}

    assert phone.heard("access") == [{"owner": False}]
    assert friend.heard("access") == [{"owner": False}]
    assert own.heard("access") == [{"owner": True}]
    phone.emit("clear_session", {})
    assert phone.heard("not_allowed") == [{"event": "clear_session"}]
    assert phone.http.post("/api/shutdown").status_code == 403


def test_forgetting_that_cannot_be_saved_says_so_and_still_works_now(phones, monkeypatch):
    phone, _code, _response = pair(phones)
    own = phones(OWN_SCREEN, connect=False)

    def full(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("openflight.trusted_phones.os.replace", full)
    assert own.http.delete("/api/my-phone").status_code == 500
    assert phone.http.post("/api/shutdown").status_code == 403


def test_codes_and_tokens_stay_out_of_logs_and_files(phones, caplog):
    caplog.set_level("DEBUG")
    phone, code, _response = pair(phones)

    token = phone.http.get_cookie(COOKIE_NAME).value
    saved = server_module.get_trusted_phones().path
    for text in (caplog.text, saved.read_text()):
        assert code not in text and token not in text
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600


@pytest.mark.parametrize("body", [None, [], {}, {"code": 5}, {"code": ""}, {"code": "é" * 8}])
def test_a_senseless_claim_is_a_plain_refusal(phones, body):
    phones(OWN_SCREEN, connect=False).http.post("/api/my-phone/code")
    assert phones(connect=False).http.post("/api/my-phone", json=body).status_code == 403


# --- the store ------------------------------------------------------------------------------


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return TrustedPhones(tmp_path / "sub" / "phones.json", clock)


def test_a_code_can_be_typed_loosely(store):
    code = store.make_code()
    assert store.claim(f" {code[:4].lower()}-{code[4:]} ")


def test_a_code_works_once_for_five_minutes(store, clock):
    code = store.make_code()
    clock.now += CODE_LIFETIME_S - 1
    assert store.claim(code)
    assert store.claim(code) is None

    late = store.make_code()
    clock.now += CODE_LIFETIME_S
    assert store.claim(late) is None


def test_a_new_code_ends_the_one_before(store):
    old, new = store.make_code(), store.make_code()
    assert store.claim(old) is None
    assert store.claim(new)


def test_too_many_wrong_tries_void_the_code(store):
    code = store.make_code()
    for _try in range(MAX_WRONG_TRIES):
        assert store.claim("wrong") is None
    assert store.claim(code) is None
    assert store.claim(store.make_code())


def test_without_a_code_nothing_can_be_claimed(store):
    assert store.claim("") is None and store.claim(None) is None


def test_a_phone_paired_twice_keeps_its_token_and_counts_once(store):
    """On an iPhone the home screen icon has its own copy of the cookie."""
    token = store.claim(store.make_code())
    assert store.claim(store.make_code(), token) == token
    assert store.count() == 1


def test_a_made_up_or_forgotten_token_is_not_kept(store):
    assert store.claim(store.make_code(), "made-up") != "made-up"
    token = store.claim(store.make_code())
    store.forget_all()
    assert store.claim(store.make_code(), token) != token


def test_phones_survive_a_restart_and_the_code_does_not(store):
    token, code = store.claim(store.make_code()), store.make_code()
    again = TrustedPhones(store.path)
    assert again.is_trusted(token) and not again.is_trusted(token + "x")
    assert not again.is_trusted(None) and not again.is_trusted("")
    assert again.claim(code) is None


def test_the_oldest_phone_goes_when_there_are_too_many(store):
    tokens = [store.claim(store.make_code()) for _ in range(MAX_PHONES + 1)]
    assert store.count() == MAX_PHONES
    assert not store.is_trusted(tokens[0]) and store.is_trusted(tokens[-1])


@pytest.mark.parametrize("text", ["", "{", "[]", '{"tokens": 3}', '{"tokens": [1, null]}'])
def test_a_damaged_file_trusts_nobody(tmp_path, text):
    path = tmp_path / "phones.json"
    path.write_text(text)
    assert TrustedPhones(path).count() == 0


def test_a_phone_that_cannot_be_saved_is_not_trusted_and_may_try_again(store, monkeypatch):
    code = store.make_code()
    with monkeypatch.context() as broken:
        broken.setattr(
            "openflight.trusted_phones.os.replace", lambda *_a: (_ for _ in ()).throw(OSError())
        )
        with pytest.raises(OSError):
            store.claim(code)
    assert store.count() == 0
    assert list(store.path.parent.iterdir()) == []
    assert store.claim(code)
    assert len(json.loads(store.path.read_text())["tokens"]) == 1
