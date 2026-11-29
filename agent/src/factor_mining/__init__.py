"""Hypothesis-driven factor mining.

The loop is ``loop.run_mining``; the round record it produces is in
``trace.py``. Design rationale lives in ``design/rd-agent-integration/`` —
notably ``03 §6.3`` for the steps, ``06`` for what feedback does, and ``09``
for which parts of the original plan were dropped after measurement.
"""

from src.factor_mining.loop import run_mining
from src.factor_mining.trace import Candidate, Round, Trace

__all__ = ["run_mining", "Trace", "Round", "Candidate"]
