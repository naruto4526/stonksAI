package com.stonksai.trading.session;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Optional;

import javax.sql.DataSource;

/** Logins in trading.kite_session. The token is stored as is: the database is reachable from this PC only. */
public final class JdbcKiteSessions implements KiteSessions {

    static final String CURRENT = """
            SELECT id, user_id, access_token, logged_in_at, valid_until
            FROM trading.kite_session
            WHERE ended_at IS NULL AND valid_until > ?
            ORDER BY id DESC
            LIMIT 1""";
    static final String END_OPEN = """
            UPDATE trading.kite_session SET ended_at = ?, end_reason = 'replaced by a new login'
            WHERE ended_at IS NULL""";
    static final String INSERT = """
            INSERT INTO trading.kite_session (user_id, access_token, logged_in_at, valid_until)
            VALUES (?, ?, ?, ?)
            RETURNING id""";
    static final String END = """
            UPDATE trading.kite_session SET ended_at = ?, end_reason = ?
            WHERE id = ? AND ended_at IS NULL""";

    private final DataSource dataSource;

    public JdbcKiteSessions(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    @Override
    public Optional<KiteSession> current(Instant now) throws SQLException {
        try (Connection connection = dataSource.getConnection();
             PreparedStatement statement = connection.prepareStatement(CURRENT)) {
            statement.setObject(1, utc(now));
            try (ResultSet row = statement.executeQuery()) {
                if (!row.next()) {
                    return Optional.empty();
                }
                return Optional.of(new KiteSession(row.getLong("id"), row.getString("user_id"), row.getString("access_token"),
                        row.getObject("logged_in_at", OffsetDateTime.class).toInstant(),
                        row.getObject("valid_until", OffsetDateTime.class).toInstant()));
            }
        }
    }

    @Override
    public KiteSession save(String userId, String accessToken, Instant loggedInAt, Instant validUntil) throws SQLException {
        try (Connection connection = dataSource.getConnection()) {
            boolean autoCommit = connection.getAutoCommit();
            connection.setAutoCommit(false);
            try {
                try (PreparedStatement end = connection.prepareStatement(END_OPEN)) {
                    end.setObject(1, utc(loggedInAt));
                    end.executeUpdate();
                }
                long id;
                try (PreparedStatement insert = connection.prepareStatement(INSERT)) {
                    insert.setString(1, userId);
                    insert.setString(2, accessToken);
                    insert.setObject(3, utc(loggedInAt));
                    insert.setObject(4, utc(validUntil));
                    try (ResultSet row = insert.executeQuery()) {
                        row.next();
                        id = row.getLong(1);
                    }
                }
                connection.commit();
                return new KiteSession(id, userId, accessToken, loggedInAt, validUntil);
            } catch (SQLException | RuntimeException e) {
                connection.rollback();
                throw e;
            } finally {
                connection.setAutoCommit(autoCommit);
            }
        }
    }

    @Override
    public void end(long id, Instant at, String reason) throws SQLException {
        try (Connection connection = dataSource.getConnection();
             PreparedStatement statement = connection.prepareStatement(END)) {
            statement.setObject(1, utc(at));
            statement.setString(2, reason);
            statement.setLong(3, id);
            statement.executeUpdate();
        }
    }

    private static OffsetDateTime utc(Instant instant) {
        return instant.atOffset(ZoneOffset.UTC);
    }
}
