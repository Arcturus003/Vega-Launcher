"""`requests` loaded on first use: importing it (urllib3, charset_normalizer) costs ~0.4 s at startup."""
import importlib
import os


class _LazyModule:
    def __init__(self, name):
        self._name = name

    def __getattr__(self, attr):
        # Only called for attributes not set on the proxy (tests may patch e.g. `mod_manager.requests.get`).
        return getattr(importlib.import_module(self._name), attr)


requests = _LazyModule("requests")


def plain_text(data):
    """The data with no "<" in its texts. Strangers write the titles, descriptions and version names on mod sites and in
    jars, and Qt reads tags in any label, tooltip or message box: <img src="//host/x.png"> makes Windows log in to that host."""
    if isinstance(data, str):
        return data.replace("<", "‹")
    if isinstance(data, list):
        return [plain_text(value) for value in data]
    if isinstance(data, dict):
        return {key: plain_text(value) for key, value in data.items()}
    return data


def save_response(response, dest_path, on_written=None):
    """Stream an HTTP response into dest_path through a .part file. A body shorter than its
    Content-Length (dropped connection) raises instead of leaving a truncated jar.
    `on_written(bytes_so_far)` reports progress and may raise to cancel."""
    part = dest_path + ".part"
    try:
        written = 0
        with open(part, "wb") as f:
            for chunk in response.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
                    written += len(chunk)
                    if on_written:
                        on_written(written)
        expected = response.headers.get("Content-Length")
        if expected and not response.headers.get("Content-Encoding") and written != int(expected):
            raise IOError(f"incomplete download: {written} of {expected} bytes")
        os.replace(part, dest_path)  # replaces an existing file in one step
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
