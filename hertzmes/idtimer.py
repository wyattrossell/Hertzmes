"""When to remind the operator to give the station's callsign.

The rule (47 CFR 97.119) is the callsign at the end of a communication and at least every
ten minutes during it. This only counts time: it is for transmissions the computer keys for
speech (the RIG page's PTT, the SAT page's TALK), where nothing else says the callsign. The
digital modes send it in their own text and are not counted.
"""

from __future__ import annotations


class IdReminder:
    def __init__(self, minutes: float = 10.0, lead_s: float = 60.0, idle_s: float = 180.0):
        self.period = max(0.0, float(minutes)) * 60.0    # 0 = no reminders
        self.lead = lead_s                               # how long before the ten minutes are up to say so
        self.idle = idle_s                               # this long without transmitting: the contact is over
        self.since: float | None = None                  # when the stretch being counted began
        self.last_tx: float | None = None

    def update(self, transmitting: bool, now: float) -> bool:
        """Call often with whether the radio is keyed for speech. True = remind now."""
        if self.period <= 0:
            self.since = self.last_tx = None
            return False
        if self.last_tx is not None and now - self.last_tx > self.idle:
            self.since = self.last_tx = None             # it went quiet: whatever comes next starts afresh
        if transmitting:
            if self.since is None:
                self.since = now
            self.last_tx = now
        if self.since is not None and now - self.since >= max(1.0, self.period - self.lead):
            self.since = now
            return True
        return False
