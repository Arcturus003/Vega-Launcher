"""`requests` loaded on first use: importing it (urllib3, charset_normalizer) costs ~0.4 s at startup."""
import importlib


class _LazyModule:
    def __init__(self, name):
        self._name = name

    def __getattr__(self, attr):
        # Only called for attributes not set on the proxy (tests may patch e.g. `mod_manager.requests.get`).
        return getattr(importlib.import_module(self._name), attr)


requests = _LazyModule("requests")
