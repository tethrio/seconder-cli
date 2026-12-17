# SPDX-License-Identifier: MIT
"""Runs one CLI process under supervision, with byte limits applied before any decoding.

The child gets its own session and process group. Its exit is detected with
waitid(WNOWAIT) so the PID stays reserved until the group has been killed, then it is reaped
with a time limit. Process-group cleanup covers ordinary descendants only: a process that
leaves the group or session may not be detected or stopped.
"""

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field

POLL_S = 0.05
CLEANUP_S = 5.0      # one shared budget for reaping and joining the readers

EXIT = "exit"
TIMEOUT = "timeout"
CANCELLED = "cancelled"
OVERSIZE = "oversize"
LOST = "lost"          # the child was reaped by someone else; its group was not signalled
FAILED = "failed"      # supervision itself failed


@dataclass
class Limits:
    deadline_s: float
    max_event_bytes: int
    max_stdout_bytes: int
    max_stderr_bytes: int


@dataclass
class RunResult:
    reason: str
    exit_status: int | None
    lines: list = field(default_factory=list)   # stdout lines, each within max_event_bytes
    stderr: bytes = b""
    stderr_truncated: bool = False
    detail: str = ""
    elapsed_s: float = 0.0


def _exited(pid):
    return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None


def _read_lines(fd, limits, out, stop, problems):
    """Splits stdout into lines. An over-long line or too much output stops the run."""
    pending = b""
    total = 0
    try:
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limits.max_stdout_bytes:
                problems.append(f"stdout over {limits.max_stdout_bytes} bytes")
                stop.set()
                break
            pending += chunk
            while True:
                cut = pending.find(b"\n")
                if cut < 0:
                    break
                line, pending = pending[:cut], pending[cut + 1:]
                if len(line) > limits.max_event_bytes:
                    problems.append(f"an output line over {limits.max_event_bytes} bytes")
                    stop.set()
                    return
                out.append(line)
            if len(pending) > limits.max_event_bytes:
                problems.append(f"an output line over {limits.max_event_bytes} bytes")
                stop.set()
                return
        if pending:
            out.append(pending)
    except OSError as e:
        problems.append(f"reading stdout failed: {e}")
        stop.set()
    finally:
        # Keep draining so the child never blocks on a full pipe while it is being stopped.
        try:
            while os.read(fd, 65536):
                pass
        except OSError:
            pass


def _read_capped(fd, cap, sink):
    """Keeps the last `cap` bytes of stderr (the final diagnostics) and flags truncation."""
    kept = bytearray()
    truncated = False
    try:
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            kept += chunk
            if len(kept) > cap:
                del kept[:len(kept) - cap]
                truncated = True
    except OSError:
        pass
    sink.append((bytes(kept), truncated))


def _write_stdin(fd, data, problems):
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
    except BrokenPipeError:
        pass   # the child closed stdin early; its own output decides the outcome
    except OSError as e:
        problems.append(f"writing stdin failed: {e}")
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def run(argv, stdin_data, env, cwd, limits, cancelled):
    """Runs argv and returns a RunResult. `cancelled` is a list that a signal handler appends to."""
    began = time.monotonic()
    try:
        child = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 start_new_session=True, close_fds=True)
    except OSError as e:
        return RunResult(FAILED, None, detail=f"cannot start {argv[0]}: {e}")

    lines, problems, err_sink = [], [], []
    stop = threading.Event()
    threads = [
        threading.Thread(target=_write_stdin, args=(os.dup(child.stdin.fileno()), stdin_data,
                                                    problems), daemon=True),
        threading.Thread(target=_read_lines, args=(child.stdout.fileno(), limits, lines, stop,
                                                   problems), daemon=True),
        threading.Thread(target=_read_capped, args=(child.stderr.fileno(), limits.max_stderr_bytes,
                                                    err_sink), daemon=True),
    ]
    child.stdin.close()
    reason = None
    try:
        for t in threads:
            t.start()
        while True:
            # Cancellation is checked first, so a signal that arrives as the child exits wins.
            if cancelled:
                reason = CANCELLED
                break
            if _exited(child.pid):
                reason = EXIT
                break
            if stop.is_set():
                reason = OVERSIZE
                break
            if time.monotonic() - began >= limits.deadline_s:
                reason = TIMEOUT
                break
            time.sleep(POLL_S)
    except ChildProcessError:
        reason = LOST
    except Exception as e:  # noqa: BLE001 - the group below must be stopped whatever happened
        reason = FAILED
        problems.append(f"supervision failed: {e}")
    finally:
        cleanup_end = time.monotonic() + CLEANUP_S
        owned = True
        try:
            _exited(child.pid)
        except ChildProcessError:
            owned = False
            reason = LOST
        if owned:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as e:
                problems.append(f"could not stop the process group: {e}")
                reason = FAILED
        try:
            child.wait(timeout=max(0.0, cleanup_end - time.monotonic()))
        except subprocess.TimeoutExpired:
            problems.append(f"still running {CLEANUP_S:.0f} s after SIGKILL")
            reason = FAILED
    for t in threads[1:]:
        t.join(max(0.0, cleanup_end - time.monotonic()))
        if t.is_alive():
            problems.append("output still open after the process stopped")
            if reason == EXIT:
                reason = FAILED
    # The reader may have hit a limit, or a signal may have arrived, just as the child exited.
    if reason == EXIT and cancelled:
        reason = CANCELLED
    elif reason == EXIT and stop.is_set():
        reason = OVERSIZE
    stderr, truncated = err_sink[0] if err_sink else (b"", False)
    return RunResult(reason, child.returncode, lines, stderr, truncated, "; ".join(problems),
                     time.monotonic() - began)
