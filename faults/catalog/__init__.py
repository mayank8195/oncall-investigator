"""Everything the injector knows, by ID. Each module in this folder defines one item.

Faults (F01-F10) break something. A fault module has:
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

Controls (C1, C2) stand in for a fault in an incident, to measure false alarms.
Instead of OWNER, FAILURE_MODE, ALIASES and SEVERITIES a control has
EXPECTED_STATUS (the answers the scorer accepts) and TRIGGER (what starts the
investigation, since no alert does); choose() ignores the severity.

Misleading signals (R1-R4) run beside a fault or a control, harmless and
unusual-looking. A signal module has ID, TITLE, apply, undo and an optional
keep like a fault's, and choose(rng, incident), which gets the fault or control
module it runs beside (R2 needs to know where the fault lives).
"""

from faults.catalog import (
    c1_no_fault,
    c2_transient_spike,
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
    r1_deprecation_noise,
    r2_unrelated_deploy,
    r3_scheduled_cpu,
    r4_reporting_query,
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

CONTROLS = {control.ID: control for control in (c1_no_fault, c2_transient_spike)}

SIGNALS = {
    signal.ID: signal
    for signal in (
        r1_deprecation_noise,
        r2_unrelated_deploy,
        r3_scheduled_cpu,
        r4_reporting_query,
    )
}
