"""The background thread that moves simulated time forward in the HTTP service.

The replay does not use this: it moves the clock itself, as fast as it can.
"""

import logging
import threading
import time

log = logging.getLogger("broker")


class Ticker(threading.Thread):
    """Every TICK_REAL_S real seconds, advance the clock and run the scheduler.

    Time advances by SIM_SPEED simulated seconds per real second, starting from
    the saved clock, so time spent while the service was stopped does not count.
    """

    def __init__(self, broker):
        super().__init__(daemon=True, name="ticker")
        self.broker = broker
        self.stopping = threading.Event()
        self.last_success = time.monotonic()
        self.errors = 0

    def run(self) -> None:
        settings = self.broker.settings
        previous, carry = time.monotonic(), 0.0
        while not self.stopping.wait(settings.tick_real_s):
            real = time.monotonic()
            carry += (real - previous) * settings.sim_speed
            previous = real
            whole, carry = int(carry), carry - int(carry)
            try:
                with self.broker.lock:
                    self.broker.tick(self.broker.now + whole)
                self.last_success = time.monotonic()
            except Exception:
                # Keep trying: one bad tick must not stop scheduling for good.
                # If every tick fails, /readyz and the alert will show it.
                self.errors += 1
                log.exception("tick_failed")

    def stop(self) -> None:
        self.stopping.set()
        self.join(timeout=10)  # let a tick that is running finish

    def seconds_since_success(self) -> float:
        return time.monotonic() - self.last_success
