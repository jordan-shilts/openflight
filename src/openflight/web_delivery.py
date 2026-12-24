"""Send the web app to phones quickly: compressed, and each file only once.

Flask sends files as they are and has the browser ask about each one again on
every load. Over the Pi's Wi-Fi, which also carries shots to the simulator,
that is 0.9 MB for a first load. The touchscreen reads from this device itself,
so its answers are left alone: compressing them would only cost time.
"""

import gzip
import threading
from collections import OrderedDict

from flask import Flask, Request, Response, request

from .request_origin import is_from_this_device

# The build puts a hash of the content in these names, so a file never changes.
_HASHED_FILES = "/assets/"
_KEEP_FOR_GOOD = "public, max-age=31536000, immutable"
_COMPRESSIBLE = frozenset(
    {
        "application/json",
        "application/javascript",
        "application/manifest+json",
        "image/svg+xml",
        "text/css",
        "text/html",
        "text/javascript",
    }
)
# Below this a response fits in a packet or two either way.
MIN_COMPRESS_BYTES = 1024
_COMPRESS_LEVEL = 6
_MAX_KEPT_FILES = 16


class _CompressedFiles:
    """The compressed build files, so each is compressed once per server run."""

    def __init__(self) -> None:
        self._files: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, path: str, etag: str, body: bytes) -> bytes:
        """``body`` compressed, from memory when this version was sent before."""
        key = (path, etag)
        with self._lock:
            kept = self._files.get(key)
        if kept is not None:
            return kept
        compressed = gzip.compress(body, _COMPRESS_LEVEL)
        with self._lock:
            self._files[key] = compressed
            while len(self._files) > _MAX_KEPT_FILES:
                self._files.popitem(last=False)
        return compressed


def _can_compress(req: Request, response: Response) -> bool:
    return (
        req.method == "GET"
        and response.status_code == 200
        and response.mimetype in _COMPRESSIBLE
        and "Content-Encoding" not in response.headers
        and (response.content_length or 0) >= MIN_COMPRESS_BYTES
    )


def _compress(req: Request, response: Response, files: _CompressedFiles) -> None:
    # Told either way, so a cache never hands the compressed copy to a client that cannot read it.
    response.vary.add("Accept-Encoding")
    if req.accept_encodings["gzip"] <= 0:
        return
    response.direct_passthrough = False
    body = response.get_data()
    etag, _weak = response.get_etag()
    if etag and req.path.startswith(_HASHED_FILES):
        compressed = files.get(req.path, etag, body)
    else:
        compressed = gzip.compress(body, _COMPRESS_LEVEL)
    response.set_data(compressed)
    response.headers["Content-Encoding"] = "gzip"
    response.headers.pop("Accept-Ranges", None)
    if etag:
        # The same content in other bytes: a weak tag still answers "not changed".
        response.set_etag(etag, weak=True)


def init_web_delivery(app: Flask) -> None:
    """Compress what goes over the network, and let browsers keep the build files."""
    files = _CompressedFiles()

    @app.after_request
    def deliver(response: Response) -> Response:
        if request.path.startswith(_HASHED_FILES) and response.status_code in (200, 304):
            response.headers["Cache-Control"] = _KEEP_FOR_GOOD
        if not is_from_this_device(request) and _can_compress(request, response):
            _compress(request, response, files)
        return response
