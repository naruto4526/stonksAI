package com.stonksai.trading.db;

import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Duration;
import java.util.Properties;
import java.util.regex.Pattern;

import org.postgresql.Driver;
import org.postgresql.PGConnection;
import org.postgresql.PGNotification;

/**
 * The control channel on a PostgreSQL connection of its own, opened straight from the driver
 * rather than borrowed from the connection pool: a pooled connection, handed back, would keep
 * the lock and the LISTEN for whoever borrowed it next.
 */
public final class PgControlChannel implements ControlChannel {

    private static final Pattern IDENTIFIER = Pattern.compile("[a-z_][a-z0-9_]*");

    private final Connection connection;
    private final PGConnection pg;

    public PgControlChannel(Connection connection) throws SQLException {
        this.connection = connection;
        this.pg = connection.unwrap(PGConnection.class);
    }

    /** Opens a connection to a jdbc:postgresql:// URL; username and password may be null. */
    public static PgControlChannel connect(String url, String username, String password) throws SQLException {
        Properties properties = new Properties();
        if (username != null) {
            properties.setProperty("user", username);
        }
        if (password != null) {
            properties.setProperty("password", password);
        }
        properties.setProperty("ApplicationName", "stonks-trader-control");
        properties.setProperty("connectTimeout", "10");
        properties.setProperty("tcpKeepAlive", "true");
        Connection connection = new Driver().connect(url, properties);
        if (connection == null) {
            throw new SQLException("Not a PostgreSQL JDBC URL (jdbc:postgresql://...): " + url);
        }
        connection.setAutoCommit(true);
        return new PgControlChannel(connection);
    }

    @Override
    public boolean tryLock(String name) throws SQLException {
        return AdvisoryLock.tryLock(connection, name);
    }

    @Override
    public void listen(String channel) throws SQLException {
        if (!IDENTIFIER.matcher(channel).matches()) {
            throw new IllegalArgumentException("not a plain channel name: " + channel);
        }
        try (Statement statement = connection.createStatement()) {
            statement.execute("LISTEN " + channel);
        }
    }

    @Override
    public int await(Duration timeout) throws SQLException {
        int millis = (int) Math.min(Integer.MAX_VALUE, Math.max(1, timeout.toMillis()));  // 0 would wait forever
        PGNotification[] notifications = pg.getNotifications(millis);
        return notifications == null ? 0 : notifications.length;
    }

    @Override
    public boolean alive() {
        try {
            return connection.isValid(5);
        } catch (SQLException e) {
            return false;
        }
    }

    @Override
    public void close() {
        try {
            connection.close();
        } catch (SQLException ignored) {
            // closing a broken connection may fail; the lock goes with it either way
        }
    }
}
