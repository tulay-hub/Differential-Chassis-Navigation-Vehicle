"""Validate the immutable acquisition stamp; never restamp old feedback."""


class FeedbackTimestampGate:
    def __init__(self):
        self.last_ns = None
        self.rejected = {}

    def accept(self, status, now_ns):
        stamp = status.get('feedback_stamp_ns')
        reason = None
        if type(stamp) is not int or stamp <= 0:
            reason = 'missing_acquisition_stamp'
        elif not -50_000_000 <= now_ns - stamp <= 300_000_000:
            reason = 'stale_or_future_acquisition_stamp'
        elif self.last_ns is not None and stamp <= self.last_ns:
            reason = 'duplicate' if stamp == self.last_ns else 'time_reversal'
        if reason is not None:
            self.rejected[reason] = self.rejected.get(reason, 0) + 1
            return None, reason
        self.last_ns = stamp
        return stamp, None
