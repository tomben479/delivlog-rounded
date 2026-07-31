#!/usr/bin/env python3
"""Run the Chromium shaping page and extract its machine-readable report."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import signal
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from engine_report_contract import (
    ContractError,
    validate_engine_manifest,
    validate_engine_results,
)


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORT = ROOT / "reports" / "browser-report.json"
MANIFEST_PATH = ROOT / "tests" / "engine_cases.json"
BROWSER_CANDIDATES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "brave-browser",
    "brave",
)
MACOS_BROWSER_CANDIDATES = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format_string: str, *args: object) -> None:
        return


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"browser gate failed: {message}")


def find_browser(explicit: str | None) -> str:
    if explicit:
        path = Path(explicit)
        require(path.is_file(), f"browser does not exist: {explicit}")
        return str(path)
    for candidate in BROWSER_CANDIDATES:
        executable = shutil.which(candidate)
        if executable:
            return executable
    for candidate in MACOS_BROWSER_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    raise SystemExit(
        "browser gate failed: no supported Chromium executable found"
    )


class CDPClient:
    def __init__(self, websocket_url: str) -> None:
        parsed = urlsplit(websocket_url)
        require(parsed.scheme == "ws", "unsupported DevTools WebSocket URL")
        require(parsed.hostname is not None, "invalid DevTools WebSocket host")
        port = parsed.port or 80
        self.socket = socket.create_connection(
            (parsed.hostname, port),
            timeout=10,
        )
        self.socket.settimeout(10)
        self.buffer = bytearray()
        self.next_id = 0
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        ).encode("ascii")
        self.socket.sendall(request)
        response = self._read_until(b"\r\n\r\n")
        require(
            response.startswith(b"HTTP/1.1 101"),
            "DevTools WebSocket handshake failed: "
            + response.decode("iso-8859-1", errors="replace")[:500],
        )
        expected_accept = base64.b64encode(
            hashlib.sha1(
                key.encode("ascii")
                + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
            ).digest()
        )
        require(
            b"sec-websocket-accept: " + expected_accept.lower()
            in response.lower(),
            "DevTools WebSocket accept key mismatch",
        )

    def close(self) -> None:
        try:
            self._send_frame(b"", opcode=0x8)
        except OSError:
            pass
        self.socket.close()

    def _read_until(self, marker: bytes) -> bytes:
        while marker not in self.buffer:
            chunk = self.socket.recv(65536)
            require(bool(chunk), "DevTools WebSocket closed unexpectedly")
            self.buffer.extend(chunk)
        end = self.buffer.index(marker) + len(marker)
        result = bytes(self.buffer[:end])
        del self.buffer[:end]
        return result

    def _read_exact(self, size: int) -> bytes:
        while len(self.buffer) < size:
            chunk = self.socket.recv(max(65536, size - len(self.buffer)))
            require(bool(chunk), "DevTools WebSocket closed unexpectedly")
            self.buffer.extend(chunk)
        result = bytes(self.buffer[:size])
        del self.buffer[:size]
        return result

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        first = 0x80 | opcode
        mask = os.urandom(4)
        length = len(payload)
        if length < 126:
            header = bytes((first, 0x80 | length))
        elif length <= 0xFFFF:
            header = bytes((first, 0x80 | 126)) + struct.pack("!H", length)
        else:
            header = bytes((first, 0x80 | 127)) + struct.pack("!Q", length)
        masked = bytes(
            value ^ mask[index % 4]
            for index, value in enumerate(payload)
        )
        self.socket.sendall(header + mask + masked)

    def _receive_text(self) -> str:
        fragments = bytearray()
        text_started = False
        while True:
            first, second = self._read_exact(2)
            finished = bool(first & 0x80)
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if second & 0x80 else None
            payload = self._read_exact(length)
            if mask is not None:
                payload = bytes(
                    value ^ mask[index % 4]
                    for index, value in enumerate(payload)
                )
            if opcode == 0x8:
                raise SystemExit(
                    "browser gate failed: DevTools WebSocket closed"
                )
            if opcode == 0x9:
                self._send_frame(payload, opcode=0xA)
                continue
            if opcode == 0x1:
                fragments = bytearray(payload)
                text_started = True
            elif opcode == 0x0 and text_started:
                fragments.extend(payload)
            else:
                continue
            if finished:
                return fragments.decode("utf-8")

    def call(
        self,
        method: str,
        params: dict[str, object] | None = None,
    ) -> dict[str, object]:
        self.next_id += 1
        identifier = self.next_id
        message = {
            "id": identifier,
            "method": method,
            "params": params or {},
        }
        self._send_frame(
            json.dumps(message, separators=(",", ":")).encode("utf-8")
        )
        while True:
            response = json.loads(self._receive_text())
            if response.get("id") != identifier:
                continue
            require("error" not in response, f"DevTools error: {response}")
            result = response.get("result")
            require(isinstance(result, dict), "invalid DevTools response")
            return result


def browser_log(log: object) -> str:
    log.seek(0)
    data = log.read()
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")[-2000:]
    return str(data)[-2000:]


def find_page_websocket(port: int, expected_url: str) -> str | None:
    try:
        with urlopen(
            f"http://127.0.0.1:{port}/json/list",
            timeout=2,
        ) as response:
            targets = json.load(response)
    except OSError:
        return None
    for target in targets:
        if (
            target.get("type") == "page"
            and target.get("url") == expected_url
            and isinstance(target.get("webSocketDebuggerUrl"), str)
        ):
            return target["webSocketDebuggerUrl"]
    return None


def stop_browser_process(process: subprocess.Popen[bytes]) -> None:
    """Stop Chromium and its descendants before deleting the profile."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    elif process.poll() is None:
        process.terminate()
    if process.poll() is None:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            process.wait(timeout=5)
    if os.name == "posix":
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def remove_profile(profile: Path) -> None:
    """Handle late Chromium profile writes without masking real leaks."""
    for attempt in range(20):
        try:
            shutil.rmtree(profile)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.1)


def run_browser(
    browser: str,
    url: str,
    capture_screenshot: bool,
) -> tuple[dict[str, object], bytes | None]:
    profile = Path(tempfile.mkdtemp(prefix="delivlog-browser-"))
    try:
        command = [
            browser,
            "--headless=new",
            "--disable-background-networking",
            "--disable-breakpad",
            "--disable-component-update",
            "--disable-default-apps",
            "--disable-extensions",
            "--disable-features=Translate",
            "--disable-sync",
            "--force-device-scale-factor=1",
            "--metrics-recording-only",
            "--no-first-run",
            "--no-default-browser-check",
            "--run-all-compositor-stages-before-draw",
            "--remote-debugging-port=0",
            "--window-size=1400,1000",
            f"--user-data-dir={profile}",
            url,
        ]
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen(
                command,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",
            )
            client: CDPClient | None = None
            try:
                port_file = Path(profile) / "DevToolsActivePort"
                deadline = time.monotonic() + 15
                while not port_file.is_file():
                    require(
                        process.poll() is None,
                        "Chromium exited before DevTools started: "
                        f"{browser_log(log)}",
                    )
                    require(
                        time.monotonic() < deadline,
                        "Chromium did not start DevTools within 15 seconds: "
                        f"{browser_log(log)}",
                    )
                    time.sleep(0.1)
                port = int(
                    port_file.read_text(encoding="utf-8").splitlines()[0]
                )
                websocket_url = None
                deadline = time.monotonic() + 15
                while websocket_url is None:
                    require(
                        process.poll() is None,
                        "Chromium exited before the test page loaded: "
                        f"{browser_log(log)}",
                    )
                    require(
                        time.monotonic() < deadline,
                        "test page did not expose DevTools within 15 seconds",
                    )
                    websocket_url = find_page_websocket(port, url)
                    if websocket_url is None:
                        time.sleep(0.1)
                client = CDPClient(websocket_url)
                client.call("Runtime.enable")
                deadline = time.monotonic() + 120
                while True:
                    result = client.call(
                        "Runtime.evaluate",
                        {
                            "expression": (
                                "window.__fontReport"
                                " ? JSON.stringify(window.__fontReport)"
                                " : null"
                            ),
                            "returnByValue": True,
                        },
                    )
                    remote = result.get("result")
                    require(
                        isinstance(remote, dict),
                        "invalid Runtime.evaluate result",
                    )
                    value = remote.get("value")
                    if isinstance(value, str):
                        screenshot = None
                        if capture_screenshot:
                            client.call("Page.enable")
                            captured = client.call(
                                "Page.captureScreenshot",
                                {
                                    "format": "png",
                                    "captureBeyondViewport": True,
                                    "fromSurface": True,
                                },
                            )
                            encoded = captured.get("data")
                            require(
                                isinstance(encoded, str),
                                "Chromium returned no screenshot data",
                            )
                            screenshot = base64.b64decode(encoded)
                        return json.loads(value), screenshot
                    require(
                        process.poll() is None,
                        "Chromium exited before producing a report: "
                        f"{browser_log(log)}",
                    )
                    require(
                        time.monotonic() < deadline,
                        "Chromium exceeded the 120-second test timeout: "
                        f"{browser_log(log)}",
                    )
                    time.sleep(0.25)
            finally:
                if client is not None:
                    client.close()
                stop_browser_process(process)
    finally:
        remove_profile(profile)


def validate_report(report: dict[str, object]) -> None:
    try:
        manifest = validate_engine_manifest(
            json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        )
        validate_engine_results("Chromium", report, manifest)
    except (json.JSONDecodeError, ContractError) as error:
        raise SystemExit(f"browser gate failed: {error}") from error


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()

    browser = find_browser(args.browser)
    handler = lambda *handler_args, **handler_kwargs: QuietHandler(
        *handler_args,
        directory=str(ROOT),
        **handler_kwargs,
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        report, screenshot = run_browser(
            browser,
            f"http://{host}:{port}/tests/browser_check.html",
            args.screenshot is not None,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    if args.screenshot is not None:
        screenshot_path = args.screenshot.resolve()
        require(
            screenshot_path.is_relative_to(ROOT),
            "screenshot must be inside the repository",
        )
        require(screenshot is not None, "Chromium returned no screenshot")
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        screenshot_path.write_bytes(screenshot)
        report["visual_evidence"] = {
            "path": screenshot_path.relative_to(ROOT).as_posix(),
            "sha256": hashlib.sha256(screenshot).hexdigest(),
            "size": len(screenshot),
        }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    validate_report(report)
    print(
        f"BROWSER PASS tests={report['tests']} "
        f"engine={report['user_agent']}"
    )


if __name__ == "__main__":
    main()
