"""Same-origin requests from the Pi's own page under names it really answers to.

1. avahi's renamed mDNS name. When the name is taken on the LAN avahi
   announces ``<name>-2.local`` while gethostname() still says ``<name>``. The
   phone page opened at http://<name>-2.local:8080 is same-origin and may shut
   down or offer the clock.
2. All of 127.0.0.0/8 is this machine (Debian maps the host name to 127.0.1.1
   in /etc/hosts).

Nothing else is loosened: a foreign origin is still refused, and a renamed
.local Host counts only for a page on that same name.
"""

from openflight.local_origin import is_local_request

PI_HOSTS = {"localhost", "127.0.0.1", "::1", "192.0.2.50", "openflight", "openflight.local"}


def test_phone_on_the_renamed_mdns_name_may_shut_down():
    assert is_local_request("http://openflight-2.local:8080", "openflight-2.local:8080", PI_HOSTS)


def test_loopback_127_0_1_1_is_this_machine():
    assert is_local_request("http://127.0.1.1:8080", "127.0.1.1:8080", PI_HOSTS)
    assert is_local_request("http://localhost:5173", "127.0.1.1:8080", PI_HOSTS)


def test_controls_that_already_passed():
    assert is_local_request("http://localhost:8080", "localhost:8080", PI_HOSTS)
    assert is_local_request("http://127.0.0.1:8080", "localhost:8080", PI_HOSTS)
    assert is_local_request("http://localhost:5173", "localhost:8080", PI_HOSTS)
    assert is_local_request("http://192.0.2.50:8080", "192.0.2.50:8080", PI_HOSTS)
    assert is_local_request(None, "192.0.2.50:8080", PI_HOSTS)
    assert not is_local_request("http://evil.example", "192.0.2.50:8080", PI_HOSTS)
    assert not is_local_request("http://evil.example", "evil.example", PI_HOSTS)


def test_a_renamed_mdns_host_is_still_refused_to_other_pages():
    assert not is_local_request("http://evil.example", "openflight-2.local:8080", PI_HOSTS)
    assert not is_local_request("http://localhost:8080", "openflight-2.local:8080", PI_HOSTS)
    assert not is_local_request("http://other.local:8080", "openflight-2.local:8080", PI_HOSTS)
    assert not is_local_request("null", "openflight-2.local:8080", PI_HOSTS)
    # no Origin: only a Host that is this machine's own name passes
    assert not is_local_request(None, "openflight-2.local:8080", PI_HOSTS)
    assert not is_local_request("http://.local", ".local", PI_HOSTS)


def test_a_loopback_page_may_not_call_the_lan_address():
    assert not is_local_request("http://127.0.1.1:8080", "192.0.2.50:8080", PI_HOSTS)
    assert not is_local_request("http://127.0.1.1:8080", "evil.example", PI_HOSTS)
