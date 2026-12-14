package com.stonksai.trading.signals;

import java.sql.SQLException;
import java.util.List;

/** Where signals come from and where their outcomes go: {@link SignalStore} in PostgreSQL, a fake in tests. */
public interface SignalSource {

    /** Signals without an outcome yet, oldest first, at most {@code limit}. */
    List<Signal> pending(int limit) throws SQLException;

    /**
     * Records a signal's outcome. False if it already had one (another process got there first)
     * or the signal is gone; recording twice never changes the first outcome.
     */
    boolean record(long decisionId, Outcome outcome) throws SQLException;
}
