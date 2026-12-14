package com.stonksai.trading.db;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;

/**
 * PostgreSQL advisory locks, named the way the decision service names its own: the key is the
 * first 8 bytes of SHA-256("stonks:" + name), as a signed big-endian number. A lock lasts as long
 * as the connection that took it, and goes when the process ends, even by a crash.
 */
public final class AdvisoryLock {

    private AdvisoryLock() {
    }

    public static long key(String name) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(("stonks:" + name).getBytes(StandardCharsets.UTF_8));
            return ByteBuffer.wrap(digest, 0, Long.BYTES).getLong();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 is missing from this Java runtime", e);
        }
    }

    /** Takes the lock on this connection; false if another connection holds it. */
    public static boolean tryLock(Connection connection, String name) throws SQLException {
        try (PreparedStatement statement = connection.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
            statement.setLong(1, key(name));
            try (ResultSet row = statement.executeQuery()) {
                return row.next() && row.getBoolean(1);
            }
        }
    }
}
