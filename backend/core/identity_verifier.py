"""Checks that the person in the driver's seat is the driver who pressed Start.

The camera program calls update() after every face-recognition attempt with the
enrolled driver the face matched (or None: no enrolled driver matched). The
verifier answers with what changed:

  START OF THE SESSION (status "pending")
    MATCHES_NEEDED results in a row for the same enrolled driver decide:
      the logged-in driver  -> "verified"
      another driver        -> "mismatch"   (the session is flagged for the admin)
    No decision within DECIDE_WITHIN seconds -> "not_verified" (stranger, no photos,
    bad light). If the logged-in driver is then recognized after all, it becomes
    "verified" (or "mismatch") later.

  DURING THE SESSION (after "verified")
    Another enrolled driver seen in every check for CHANGE_SECONDS in a row
    -> "driver_changed": the camera ends the session. The first part stays with
    the logged-in driver; the new driver must log in and press Start.
    Unrecognized frames (None) never end a session: bad light is not a new driver.
"""

MATCHES_NEEDED = 5
DECIDE_WITHIN = 30.0
CHANGE_SECONDS = 10.0


class IdentityVerifier:

    def __init__(self, expected_driver_id, started_at,
                 matches_needed=MATCHES_NEEDED, decide_within=DECIDE_WITHIN,
                 change_seconds=CHANGE_SECONDS):
        self.expected = str(expected_driver_id)
        self.started_at = started_at
        self.matches_needed = matches_needed
        self.decide_within = decide_within
        self.change_seconds = change_seconds

        self.status = "pending"
        self.observed_driver_id = None     # the other driver, for a mismatch / change
        self.best_score = None             # score of the deciding matches

        self._candidate = None             # same result seen ... times in a row
        self._count = 0
        self._other_since = None           # when another driver started to be seen
        self._other_id = None

    @property
    def check_interval(self):
        """Seconds between recognition attempts: fast while deciding, slower after."""
        return 0.5 if self.status in ("pending", "not_verified") else 1.0

    def update(self, matched_driver_id, now, score=None):
        """matched_driver_id: the enrolled driver the face matched, or None.
        Returns None, or one of "verified", "mismatch", "not_verified",
        "driver_changed" when something changed."""
        matched = None if matched_driver_id is None else str(matched_driver_id)

        if self.status in ("pending", "not_verified"):
            return self._deciding(matched, now, score)
        if self.status == "verified":
            return self._watching(matched, now)
        return None                        # mismatch: stays flagged for the admin

    def timed_out(self, now):
        """Call every frame: decides 'not_verified' even when no face was checked."""
        if self.status == "pending" and now - self.started_at >= self.decide_within:
            self.status = "not_verified"
            return "not_verified"
        return None

    # ------------------------------------------------------------------

    def _deciding(self, matched, now, score):
        if matched is not None and matched == self._candidate:
            self._count += 1
        else:
            self._candidate, self._count = matched, 1 if matched is not None else 0

        if matched is not None and self._count >= self.matches_needed:
            self.best_score = score
            if matched == self.expected:
                self.status, self.observed_driver_id = "verified", None
                return "verified"
            self.status, self.observed_driver_id = "mismatch", matched
            return "mismatch"

        return self.timed_out(now)

    def _watching(self, matched, now):
        if matched is None or matched == self.expected or matched != self._other_id:
            self._other_since = None
            self._other_id = matched if matched not in (None, self.expected) else None
            if self._other_id is not None:
                self._other_since = now
            return None

        if now - self._other_since >= self.change_seconds:
            self.status = "driver_changed"
            self.observed_driver_id = self._other_id
            return "driver_changed"
        return None