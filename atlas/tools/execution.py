"""Bounded output, process-group cleanup and cooperative cancellation."""
import os
import signal
import subprocess
import tempfile
import time
from contextvars import ContextVar

cancel_event = ContextVar('atlas_execution_cancel', default=None)


def execute(command, cwd, timeout=120, shell=False):
    stop = cancel_event.get()
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        proc = subprocess.Popen(command, cwd=cwd, shell=shell, stdout=stdout, stderr=stderr, start_new_session=os.name=='posix')
        deadline = time.monotonic()+timeout
        reason = None
        while proc.poll() is None:
            if (stop and stop.is_set()) or time.monotonic() >= deadline:
                reason = 'cancelled' if stop and stop.is_set() else 'timeout'
                try:
                    if os.name=='posix': os.killpg(proc.pid, signal.SIGTERM)
                    else: proc.terminate()
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    if os.name=='posix': os.killpg(proc.pid, signal.SIGKILL)
                    else: proc.kill()
                    proc.wait()
                except ProcessLookupError: pass
                break
            time.sleep(.05)
        def tail(file, count):
            file.seek(0,2); size=file.tell(); file.seek(max(0,size-count))
            return file.read().decode('utf-8', errors='replace')
        result={'exit_code':proc.returncode,'stdout':tail(stdout,8000),'stderr':tail(stderr,4000)}
        if reason: result.update(ok=False,error='Execução interrompida: '+reason,reason=reason)
        return result
