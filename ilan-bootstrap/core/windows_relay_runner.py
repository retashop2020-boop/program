import ctypes
import os
import signal
import threading
from ctypes import wintypes

from core.relay_lifecycle import RelayLifecycle, RelayLifecycleConfig
from core.relay_server import RelayHTTPServer
from core.relay_session import RelaySessionManager
from windows.TelegramReplyWatcher.bridge.event_queue import EventQueue
from windows.TelegramReplyWatcher.bridge.native_host import default_database_path

BIND_HOST = "172.24.32.1"
PORT = 18765

def build_server(*, config, session_manager, on_shutdown_requested):
    approval_queue = EventQueue(default_database_path())
    return RelayHTTPServer(
        (config.bind_host, config.port),
        session_manager,
        on_shutdown_requested=on_shutdown_requested,
        approval_queue=approval_queue,
    )

def build_session_manager(config):
    return RelaySessionManager(suspect_after_seconds=config.suspect_after_seconds, recoverable_after_seconds=config.recoverable_after_seconds, lease_timeout_seconds=config.lease_timeout_seconds)

def main():
    if os.name != "nt":
        raise RuntimeError("Windows Relay Runner requires Windows")

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_event = kernel32.CreateEventW
    create_event.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    create_event.restype = wintypes.HANDLE
    wait_event = kernel32.WaitForSingleObject
    wait_event.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait_event.restype = wintypes.DWORD
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    event_name = f"Local\\IlanWindowsRelayStop-{os.getpid()}"
    event_handle = create_event(None, True, False, event_name)
    if not event_handle:
        raise ctypes.WinError(ctypes.get_last_error())

    lifecycle = None
    try:
        config = RelayLifecycleConfig(bind_host=BIND_HOST, port=PORT, heartbeat_interval_seconds=5.0, suspect_after_seconds=30.0, recoverable_after_seconds=60.0, lease_timeout_seconds=120.0)
        lifecycle = RelayLifecycle(config, server_factory=build_server, session_manager_factory=build_session_manager)
        stop_event = threading.Event()

        def request_stop(signum, frame):
            stop_event.set()

        signal.signal(signal.SIGINT, request_stop)
        signal.signal(signal.SIGTERM, request_stop)
        if hasattr(signal, "SIGBREAK"):
            signal.signal(signal.SIGBREAK, request_stop)

        lifecycle.start()
        print(f"Windows Relay listening at {BIND_HOST}:{PORT}; PID={os.getpid()}; STOP_EVENT={event_name}", flush=True)
        while not stop_event.is_set():
            result = wait_event(event_handle, 500)
            if result == 0:
                break
            if result == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            if lifecycle.state == "STOPPED":
                break
    finally:
        try:
            if lifecycle is not None:
                lifecycle.stop()
        finally:
            close_handle(event_handle)
        print("Windows Relay stopped.", flush=True)

if __name__ == "__main__":
    main()
