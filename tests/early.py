"""Loaded via `-p` before any pytest plugin.

Home Assistant aliases `httpx` to its successor on import and refuses to do so
if `httpx` is already loaded. The test plugin imports `httpx` (through respx)
first, so Home Assistant has to be imported ahead of it.

On Windows the two Unix-only modules Home Assistant imports are stubbed, so the
tests can also run on a development PC. CI runs on Linux with the real modules.
"""

import sys
import types

if sys.platform == "win32":
    fcntl = types.ModuleType("fcntl")
    fcntl.flock = lambda *args: None
    fcntl.LOCK_EX = fcntl.LOCK_NB = fcntl.LOCK_UN = 0
    sys.modules["fcntl"] = fcntl
    resource = types.ModuleType("resource")
    resource.RLIMIT_NOFILE = 7
    resource.getrlimit = lambda *args: (2048, 2048)
    resource.setrlimit = lambda *args: None
    sys.modules["resource"] = resource

    # The Windows event loop needs a local socket pair, which the test plugin
    # blocks. Outgoing connections stay blocked in CI.
    import pytest_socket

    pytest_socket.disable_socket = lambda *args, **kwargs: None

import homeassistant  # noqa: F401
from homeassistant.components import logger
from homeassistant.components.logger import helpers as logger_helpers

# The test plugin predates Home Assistant 2026.12, where this moved into
# `logger.helpers`.
if not hasattr(logger, "_clear_logger_overwrites"):
    logger._clear_logger_overwrites = logger_helpers._clear_logger_overwrites

# Its autouse Bluetooth mock patches a name that newer habluetooth releases no
# longer have. This integration does not use Bluetooth.
try:
    import habluetooth.util
except ImportError:
    pass
else:
    if not hasattr(habluetooth.util, "recover_adapter"):
        habluetooth.util.recover_adapter = None
