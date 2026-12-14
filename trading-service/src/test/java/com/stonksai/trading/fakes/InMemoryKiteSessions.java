package com.stonksai.trading.fakes;

import java.sql.SQLException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

import com.stonksai.trading.session.KiteSession;
import com.stonksai.trading.session.KiteSessions;

/** trading.kite_session in memory, with the same rules as the SQL. */
public final class InMemoryKiteSessions implements KiteSessions {

    public static final class Row {
        public final KiteSession session;
        public Instant endedAt;
        public String endReason;

        Row(KiteSession session) {
            this.session = session;
        }
    }

    public final List<Row> rows = new ArrayList<>();
    public volatile SQLException failing;

    @Override
    public synchronized Optional<KiteSession> current(Instant now) throws SQLException {
        if (failing != null) {
            throw failing;
        }
        for (int i = rows.size() - 1; i >= 0; i--) {
            Row row = rows.get(i);
            if (row.endedAt == null && row.session.validUntil().isAfter(now)) {
                return Optional.of(row.session);
            }
        }
        return Optional.empty();
    }

    @Override
    public synchronized KiteSession save(String userId, String accessToken, Instant loggedInAt, Instant validUntil)
            throws SQLException {
        if (failing != null) {
            throw failing;
        }
        for (Row row : rows) {
            if (row.endedAt == null) {
                row.endedAt = loggedInAt;
                row.endReason = "replaced by a new login";
            }
        }
        KiteSession session = new KiteSession(rows.size() + 1, userId, accessToken, loggedInAt, validUntil);
        rows.add(new Row(session));
        return session;
    }

    @Override
    public synchronized void end(long id, Instant at, String reason) throws SQLException {
        if (failing != null) {
            throw failing;
        }
        for (Row row : rows) {
            if (row.session.id() == id && row.endedAt == null) {
                row.endedAt = at;
                row.endReason = reason;
            }
        }
    }
}
