"""The web app goes to phones compressed, and its build files only once."""

import gzip
import json

import pytest
from flask import Flask, Response, jsonify

from openflight import server as server_module
from openflight.web_delivery import MIN_COMPRESS_BYTES, init_web_delivery

PHONE = {"REMOTE_ADDR": "192.168.1.50"}
GZIP = {"Accept-Encoding": "gzip, deflate"}
SCRIPT = "console.log('shot');\n" * 500
ROWS = [{"club": "7-iron", "carry_yards": 150}] * 200


@pytest.fixture
def client(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-abc123.js").write_text(SCRIPT)
    (tmp_path / "assets" / "font-abc123.woff2").write_bytes(b"\0" * 5000)
    (tmp_path / "manifest.webmanifest").write_text("{}")
    app = Flask(__name__, static_folder=str(tmp_path), static_url_path="")
    init_web_delivery(app)

    @app.route("/api/rows")
    def rows():
        return jsonify(ROWS), 200, {"Cache-Control": "no-store"}

    @app.route("/api/stream")
    def stream():
        return Response(iter(["data: 1\n\n"] * 500), mimetype="text/event-stream")

    return app.test_client()


def get(client, path, **headers):
    return client.get(path, headers={**GZIP, **headers}, environ_overrides=PHONE)


def test_a_phone_gets_the_script_compressed_and_whole(client):
    response = get(client, "/assets/index-abc123.js")

    assert response.headers["Content-Encoding"] == "gzip"
    assert int(response.headers["Content-Length"]) == len(response.data) < len(SCRIPT) / 4
    assert gzip.decompress(response.data).decode() == SCRIPT
    assert "Accept-Encoding" in response.headers["Vary"]
    # The second time it comes from memory, and must be the same.
    assert get(client, "/assets/index-abc123.js").data == response.data


def test_a_build_file_is_kept_for_good_and_others_are_asked_about(client):
    for path in ("/assets/index-abc123.js", "/assets/font-abc123.woff2"):
        assert "immutable" in get(client, path).headers["Cache-Control"]
    assert get(client, "/manifest.webmanifest").headers["Cache-Control"] == "no-cache"
    assert get(client, "/api/rows").headers["Cache-Control"] == "no-store"


def test_a_missing_build_file_is_not_kept(client):
    response = get(client, "/assets/index-old.js")

    assert response.status_code == 404
    assert "immutable" not in response.headers.get("Cache-Control", "")


def test_the_compressed_copy_still_answers_not_changed(client):
    etag = get(client, "/assets/index-abc123.js").headers["ETag"]

    response = get(client, "/assets/index-abc123.js", **{"If-None-Match": etag})

    assert response.status_code == 304
    assert response.data == b""


def test_a_new_version_under_the_same_name_is_not_the_old_one(client, tmp_path):
    get(client, "/assets/index-abc123.js")
    changed = SCRIPT + "// changed\n"
    (tmp_path / "assets" / "index-abc123.js").write_text(changed)

    assert gzip.decompress(get(client, "/assets/index-abc123.js").data).decode() == changed


def test_stored_shots_are_compressed(client):
    response = get(client, "/api/rows")

    assert response.headers["Content-Encoding"] == "gzip"
    assert json.loads(gzip.decompress(response.data)) == ROWS


@pytest.mark.parametrize("path", ["/assets/font-abc123.woff2", "/manifest.webmanifest"])
def test_fonts_and_tiny_files_go_as_they_are(client, path):
    assert MIN_COMPRESS_BYTES > 2
    assert "Content-Encoding" not in get(client, path).headers


def test_the_live_stream_is_never_held_back(client):
    response = get(client, "/api/stream")

    assert response.is_streamed
    assert "Content-Encoding" not in response.headers


def test_part_of_a_file_is_sent_as_it_is(client):
    response = get(client, "/assets/index-abc123.js", Range="bytes=0-1999")

    assert response.status_code == 206
    assert "Content-Encoding" not in response.headers
    assert response.data.decode() == SCRIPT[:2000]


@pytest.mark.parametrize("accepted", ["identity", "gzip;q=0"])
def test_a_client_that_cannot_unpack_gets_plain_text(client, accepted):
    response = get(client, "/assets/index-abc123.js", **{"Accept-Encoding": accepted})

    assert "Content-Encoding" not in response.headers
    assert response.data.decode() == SCRIPT


def test_the_monitors_own_screen_gets_it_uncompressed(client):
    response = client.get("/assets/index-abc123.js", headers=GZIP)

    assert "Content-Encoding" not in response.headers
    assert response.data.decode() == SCRIPT


def test_the_real_server_uses_it():
    response = get(server_module.app.test_client(), "/history")

    assert response.headers["Content-Encoding"] == "gzip"
