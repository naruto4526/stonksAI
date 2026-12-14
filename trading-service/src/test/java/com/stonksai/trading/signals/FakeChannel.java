package com.stonksai.trading.signals;

import java.sql.SQLException;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;

import com.stonksai.trading.db.ControlChannel;

/** A control channel without a database: a lock that is free or not, and NOTIFYs sent by hand. */
final class FakeChannel implements ControlChannel {

    final List<String> listening = new CopyOnWriteArrayList<>();
    final Semaphore notifications = new Semaphore(0);
    volatile boolean lockFree = true;
    volatile boolean locked;
    volatile boolean alive = true;
    volatile boolean closed;

    void notifyNow() {
        notifications.release();
    }

    @Override
    public boolean tryLock(String name) {
        locked = lockFree;
        return locked;
    }

    @Override
    public void listen(String channel) {
        listening.add(channel);
    }

    @Override
    public int await(Duration timeout) throws SQLException {
        if (!alive || closed) {
            throw new SQLException("This connection has been closed.");
        }
        try {
            return notifications.tryAcquire(timeout.toMillis(), TimeUnit.MILLISECONDS) ? 1 : 0;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return 0;
        }
    }

    @Override
    public boolean alive() {
        return alive && !closed;
    }

    @Override
    public void close() {
        closed = true;
    }
}
