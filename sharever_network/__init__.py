"""Sharever Network: private game network between Sharever crew members.

The transport is the Go program sharever-netd (see netd/). This package is the
Connect side: ``NetworkSupervisor`` runs netd and keeps a world's session alive.
"""

from .backend import Backend, BackendError, HttpBackend
from .client import NetdClient, NetdError, network_home
from .supervisor import NetworkSupervisor, default_exe

__all__ = [
    "Backend", "BackendError", "HttpBackend",
    "NetdClient", "NetdError", "network_home",
    "NetworkSupervisor", "default_exe",
]
