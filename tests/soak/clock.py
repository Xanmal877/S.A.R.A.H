"""One controlled source for wall, monotonic and boot time.

`install` must run before the application is imported, so that default arguments such
as `clock_fn=time.monotonic` and `from datetime import datetime` pick up the fakes."""
import datetime as dt
import time

REAL_MONOTONIC = time.monotonic
_strftime, _localtime, _gmtime = time.strftime, time.localtime, time.gmtime
_datetime, _date = dt.datetime, dt.date


class Clock:
    wall = 0.0
    mono = 1000.0
    boot = 1000.0

    def advance(self, seconds, suspended=False):
        self.wall += seconds
        self.boot += seconds
        if not suspended:
            self.mono += seconds


CLOCK = Clock()


class _Like(type):
    def __instancecheck__(cls, value):
        return isinstance(value, cls.__mro__[1])


class FakeDatetime(_datetime, metaclass=_Like):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(CLOCK.wall, tz)

    @classmethod
    def utcnow(cls):
        return cls.fromtimestamp(CLOCK.wall, dt.timezone.utc).replace(tzinfo=None)


class FakeDate(_date, metaclass=_Like):
    @classmethod
    def today(cls):
        return cls.fromtimestamp(CLOCK.wall)


def install():
    time.time = lambda: CLOCK.wall
    time.time_ns = lambda: int(CLOCK.wall * 1e9)
    time.monotonic = lambda: CLOCK.mono
    time.clock_gettime = lambda which: CLOCK.boot if which == time.CLOCK_BOOTTIME else CLOCK.mono
    time.localtime = lambda t=None: _localtime(CLOCK.wall if t is None else t)
    time.gmtime = lambda t=None: _gmtime(CLOCK.wall if t is None else t)
    time.strftime = lambda fmt, t=None: _strftime(fmt, time.localtime() if t is None else t)
    dt.datetime, dt.date = FakeDatetime, FakeDate
