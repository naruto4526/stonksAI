package com.stonksai.trading.signals;

import java.sql.SQLException;

/** Where snapshots go: {@link JdbcSnapshots} in trading.signal_snapshots, a fake in tests. */
public interface Snapshots {

    /** Saves a snapshot; false if the signal already has one (the first stays). */
    boolean save(Snapshot snapshot) throws SQLException;
}
