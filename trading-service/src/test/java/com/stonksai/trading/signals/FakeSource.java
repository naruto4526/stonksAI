package com.stonksai.trading.signals;

import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Signals and outcomes in memory, with a switch to make every call fail. */
final class FakeSource implements SignalSource {

    final Map<Long, Signal> signals = new LinkedHashMap<>();
    final Map<Long, Outcome> outcomes = new LinkedHashMap<>();
    /** Signals that pending() still returns after another process recorded them (a race). */
    final Set<Long> raced = new HashSet<>();
    volatile SQLException failing;
    volatile int pendingCalls;

    synchronized void add(Signal... added) {
        for (Signal signal : added) {
            signals.put(signal.decisionId(), signal);
        }
    }

    synchronized Outcome outcome(long decisionId) {
        return outcomes.get(decisionId);
    }

    @Override
    public synchronized List<Signal> pending(int limit) throws SQLException {
        pendingCalls++;
        if (failing != null) {
            throw failing;
        }
        List<Signal> pending = new ArrayList<>();
        for (Signal signal : signals.values()) {
            if ((!outcomes.containsKey(signal.decisionId()) || raced.contains(signal.decisionId())) && pending.size() < limit) {
                pending.add(signal);
            }
        }
        return pending;
    }

    @Override
    public synchronized boolean record(long decisionId, Outcome outcome) throws SQLException {
        if (failing != null) {
            throw failing;
        }
        if (!signals.containsKey(decisionId) || outcomes.containsKey(decisionId)) {
            return false;
        }
        outcomes.put(decisionId, outcome);
        return true;
    }
}
