package com.stonksai.trading.db;

import java.sql.SQLException;
import java.time.Duration;

/**
 * One long-lived database connection that holds this instance's lock and receives the
 * decision service's NOTIFY messages. If it breaks, the lock is gone too, so the service exits
 * and Docker starts a fresh one. {@link PgControlChannel} in PostgreSQL; a fake in tests.
 */
public interface ControlChannel extends AutoCloseable {

    /** Opens a new channel. */
    @FunctionalInterface
    interface Opener {
        ControlChannel open() throws SQLException;
    }

    /** Takes the named lock for as long as this channel lives; false if someone else holds it. */
    boolean tryLock(String name) throws SQLException;

    /** Starts receiving NOTIFY messages sent on the channel. */
    void listen(String channel) throws SQLException;

    /** Waits until a NOTIFY arrives or the timeout passes; returns how many arrived (0: none). */
    int await(Duration timeout) throws SQLException;

    /** Whether the connection still works. */
    boolean alive();

    /** Closes the connection, which releases the lock. Never throws. */
    @Override
    void close();
}
