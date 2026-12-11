"""Raises the automatic "driver not responding" alarm.

If the driver's eyes stay closed for NOT_RESPONDING_SECONDS in a row - while
the drowsiness alerts keep playing - the driver may be unconscious. The camera
then asks for help (an emergency on the dashboard) once for that closure; the
eyes must open again before another alarm can be raised.
"""

NOT_RESPONDING_SECONDS = 25.0   # long enough not to call for help when the driver is only drowsy


class NotRespondingWatch:

    def __init__(self, seconds=NOT_RESPONDING_SECONDS):
        self.seconds = seconds
        self._raised = False

    def update(self, eyes_closed_seconds):
        """eyes_closed_seconds: from EarTracker ('closed_duration'), 0 when open.
        Returns True exactly once per long closure."""
        if not eyes_closed_seconds:
            self._raised = False
            return False
        if eyes_closed_seconds >= self.seconds and not self._raised:
            self._raised = True
            return True
        return False
