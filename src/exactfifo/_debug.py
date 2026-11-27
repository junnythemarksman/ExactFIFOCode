"""Switchable debug checks and loggers.

Set the environment variable ``EXACTFIFO_DEBUG=1``, or call ``set_debug(True)``
(the command-line option ``--debug`` does this), to turn on the invariant
checks (mass balance, no negative occupancy, node validity). The checks only
read values, so turning them on never changes a result. Loggers follow three
namespaces: ``calc.*`` for numeric traces, ``perf.*`` for timing and counts,
and ``calc.verify`` for solution-correctness probes.
"""
from __future__ import annotations

import logging
import os

DEBUG: bool = os.environ.get("EXACTFIFO_DEBUG", "") == "1"

calc_ctm = logging.getLogger("calc.ctm")
calc_verify = logging.getLogger("calc.verify")
perf_ctm = logging.getLogger("perf.ctm")
perf_discretize = logging.getLogger("perf.discretize")


def set_debug(on: bool) -> None:
    """Turn the invariant checks and the ``calc.*`` and ``perf.*`` debug logs on or off.

    Modules read ``DEBUG`` through this module at call time, so the change
    takes effect for every later call. Turning it off returns both logger
    trees to their inherited level.
    """
    global DEBUG
    DEBUG = on
    level = logging.DEBUG if on else logging.NOTSET
    logging.getLogger("calc").setLevel(level)
    logging.getLogger("perf").setLevel(level)


def check(cond: bool, msg: str) -> None:
    """Raise ``AssertionError`` with ``msg`` when ``cond`` is false.

    Callers guard each call with ``if DEBUG:`` so the message and the condition
    are not built when the checks are off.
    """
    if not cond:
        raise AssertionError(msg)
