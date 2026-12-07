"""Every fault the injector knows, by ID. Each module in this folder defines one fault.

A fault module has:
  ID, TITLE                   "F07", and one line for people
  OWNER, FAILURE_MODE         the right answer: which component, failing how
  ALIASES                     other answers the scorer accepts as the same (D53)
  SEVERITIES                  per severity, the range each setting is picked from
  choose(rng, severity)       picks this incident's settings; same seed, same settings
  apply(settings)             turns the fault on
  undo()                      turns it off; safe to run when it is already off
  keep(settings)              optional: called every few seconds while the fault is
                              on, to put it back if the service restarted (a
                              restart resets runtime settings, a real bug doesn't go away)
"""

from faults.catalog import (
    f01_missing_index,
    f02_connection_leak,
    f03_memory_leak,
    f04_gc_pressure,
    f05_bad_config,
    f06_cache_unavailable,
    f07_slow_bank,
    f08_bug_after_deploy,
    f09_cpu_saturation,
    f10_lock_contention,
)

FAULTS = {
    fault.ID: fault
    for fault in (
        f01_missing_index,
        f02_connection_leak,
        f03_memory_leak,
        f04_gc_pressure,
        f05_bad_config,
        f06_cache_unavailable,
        f07_slow_bank,
        f08_bug_after_deploy,
        f09_cpu_saturation,
        f10_lock_contention,
    )
}
