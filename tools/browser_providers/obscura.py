"""Obscura local browser provider.

Obscura (https://github.com/h4ckf0r0day/obscura) is an open-source headless
browser engine written in Rust that embeds V8 and speaks the Chrome DevTools
Protocol. Unlike Browserbase / Firecrawl this runs **locally** at near-zero
cost: we spawn ``obscura serve --port <port>`` and hand the resulting CDP
endpoint to agent-browser, exactly like a cloud session — only the websocket
lives on 127.0.0.1.

Why use it over the bundled local Chromium backend:
- ~30 MB RAM / 70 MB binary vs Chrome's 200+ / 300+ MB
- ~85 ms cold start vs ~500 ms
- Built-in stealth (fingerprint randomization, tracker blocking)
- No Chrome / Node install required

Environment variables:
- OBSCURA_BIN: path to the obscura binary (default: ``obscura`` on PATH)
- OBSCURA_PORT: fixed CDP port. If unset, a free port is picked per session.
- OBSCURA_STEALTH: "true"/"false" — pass ``--stealth`` to serve (default: true)
- OBSCURA_SERVE_ARGS: extra space-separated args appended to ``obscura serve``
- OBSCURA_STARTUP_TIMEOUT: seconds to wait for the CDP server (default: 15)
"""

import logging
import os
import shlex
import shutil
import socket
import subprocess
import time
import uuid
from typing import Dict, Optional

import requests

from tools.browser_providers.base import CloudBrowserProvider

logger = logging.getLogger(__name__)

# session_id -> Popen handle, so close_session / emergency_cleanup can reap it.
_PROCESSES: Dict[str, subprocess.Popen] = {}


def _obscura_bin() -> str:
    return os.environ.get("OBSCURA_BIN", "obscura")


def _stealth_enabled() -> bool:
    return os.environ.get("OBSCURA_STEALTH", "true").strip().lower() not in (
        "0",
        "false",
        "no",
    )


def _pick_free_port() -> int:
    fixed = os.environ.get("OBSCURA_PORT")
    if fixed:
        return int(fixed)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ObscuraProvider(CloudBrowserProvider):
    """Local Obscura headless-browser backend (CDP over 127.0.0.1)."""

    def provider_name(self) -> str:
        return "Obscura"

    def is_configured(self) -> bool:
        # Cheap, no network: just confirm the binary is reachable.
        bin_path = _obscura_bin()
        return bool(shutil.which(bin_path) or os.path.isfile(bin_path))

    # ------------------------------------------------------------------
    # Session lifecycle
    # ------------------------------------------------------------------

    def _build_command(self, port: int) -> list:
        cmd = [_obscura_bin(), "serve", "--port", str(port)]
        if _stealth_enabled():
            cmd.append("--stealth")
        extra = os.environ.get("OBSCURA_SERVE_ARGS")
        if extra:
            cmd.extend(shlex.split(extra))
        return cmd

    def _wait_for_cdp(self, port: int, timeout: float) -> None:
        version_url = f"http://127.0.0.1:{port}/json/version"
        deadline = time.monotonic() + timeout
        last_err: Optional[Exception] = None
        while time.monotonic() < deadline:
            try:
                # proxies disabled: the CDP server is on 127.0.0.1 and must never
                # be routed through a system/HTTP proxy (Windows reads one from the
                # registry, which makes localhost requests time out).
                resp = requests.get(
                    version_url, timeout=2, proxies={"http": None, "https": None}
                )
                if resp.ok and resp.json().get("webSocketDebuggerUrl"):
                    return
            except Exception as exc:  # not up yet
                last_err = exc
            time.sleep(0.2)
        raise RuntimeError(
            f"Obscura CDP server did not become ready on port {port} "
            f"within {timeout}s (last error: {last_err})"
        )

    def create_session(self, task_id: str) -> Dict[str, object]:
        port = _pick_free_port()
        session_id = f"obscura_{task_id}_{uuid.uuid4().hex[:8]}"
        timeout = float(os.environ.get("OBSCURA_STARTUP_TIMEOUT", "15"))

        cmd = self._build_command(port)
        logger.info("Launching Obscura: %s", " ".join(cmd))

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # New process group so we can kill cleanly on Windows & POSIX.
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                f"Obscura binary not found ({_obscura_bin()!r}). "
                "Install it (https://github.com/h4ckf0r0day/obscura) or set "
                "OBSCURA_BIN to its full path."
            ) from exc

        _PROCESSES[session_id] = proc

        try:
            self._wait_for_cdp(port, timeout)
        except Exception:
            self.close_session(session_id)
            raise

        logger.info("Obscura session %s ready on port %d", session_id, port)
        return {
            "session_name": session_id,
            "bb_session_id": session_id,
            "cdp_url": f"http://127.0.0.1:{port}",
            "features": {"obscura": True, "stealth": _stealth_enabled(), "local": True},
        }

    def close_session(self, session_id: str) -> bool:
        proc = _PROCESSES.pop(session_id, None)
        if proc is None:
            logger.debug("No Obscura process tracked for session %s", session_id)
            return False
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            logger.debug("Closed Obscura session %s", session_id)
            return True
        except Exception as e:
            logger.error("Exception closing Obscura session %s: %s", session_id, e)
            return False

    def emergency_cleanup(self, session_id: str) -> None:
        proc = _PROCESSES.pop(session_id, None)
        if proc is None:
            return
        try:
            proc.kill()
        except Exception as e:
            logger.debug("Emergency cleanup failed for Obscura session %s: %s", session_id, e)
