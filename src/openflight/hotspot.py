"""The Pi's own Wi-Fi, as scripts/setup/network-fallback/install.sh wrote it down."""

from dataclasses import dataclass
from pathlib import Path

HOTSPOT_FILE = Path(".config") / "openflight" / "hotspot.txt"


@dataclass(frozen=True)
class Hotspot:
    """How to join the Pi's own network. The password is for this device's screen only."""

    ssid: str
    password: str
    address: str

    def __repr__(self) -> str:
        """Without the password, so it cannot end up in a log."""
        return f"Hotspot(ssid={self.ssid!r}, address={self.address!r})"


def read_hotspot(path: Path | None = None) -> Hotspot | None:
    """The saved hotspot, or None when it was never set up or cannot be read."""
    try:
        text = (path or Path.home() / HOTSPOT_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    saved = {}
    for line in text.splitlines():
        name, colon, value = line.partition(":")
        if colon:
            saved[name.strip()] = value.strip()
    ssid, password, address = (saved.get(name) for name in ("Network", "Password", "Pi"))
    if not ssid or not password or not address:
        return None
    return Hotspot(ssid=ssid, password=password, address=address)
