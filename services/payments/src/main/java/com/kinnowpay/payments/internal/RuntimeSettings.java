package com.kinnowpay.payments.internal;

import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * Values operators can change while the service runs, without a restart. Code that
 * depends on one asks for it by name each time, so a change applies to the next request.
 */
@Component
public class RuntimeSettings {

    /** Every setting and its default. */
    static final Map<String, Object> DEFAULTS = Map.of(
            // Share of charges, in percent, checked for an earlier charge by QuickChargeCheck
            "quick_charge_check_percent", 0,
            // Ranges in the card-range list that IssuerLookup builds; 0: no lookup
            "issuer_lookup_ranges", 0);

    private final Map<String, Object> defaults;
    // Requests read while an operator writes, on different threads
    private final Map<String, Object> current = new ConcurrentHashMap<>();

    @Autowired
    public RuntimeSettings() {
        this(DEFAULTS);
    }

    RuntimeSettings(Map<String, Object> defaults) {
        this.defaults = Map.copyOf(defaults);
        current.putAll(defaults);
    }

    public boolean flag(String name) {
        return (Boolean) current.get(name);
    }

    public long number(String name) {
        return ((Number) current.get(name)).longValue();
    }

    /** The current values, sorted by name. */
    public Map<String, Object> all() {
        return new TreeMap<>(current);
    }

    /**
     * Changes only known settings, each to a value of its own type; all or nothing.
     *
     * @throws IllegalArgumentException naming the first change that is refused
     */
    public synchronized void change(Map<String, Object> changes) {
        for (var entry : changes.entrySet()) {
            Object fallback = defaults.get(entry.getKey());
            Object value = entry.getValue();
            if (fallback == null) {
                throw new IllegalArgumentException("unknown setting: " + entry.getKey());
            }
            boolean sameKind = fallback instanceof Boolean
                    ? value instanceof Boolean
                    : value instanceof Number && !(value instanceof Boolean);
            if (!sameKind) {
                throw new IllegalArgumentException(entry.getKey() + " must be " + fallback.getClass().getSimpleName());
            }
        }
        current.putAll(changes);
    }

    /** Every setting back to its default. */
    public synchronized void reset() {
        current.clear();
        current.putAll(defaults);
    }
}
