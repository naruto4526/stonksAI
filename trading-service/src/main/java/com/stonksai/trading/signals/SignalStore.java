package com.stonksai.trading.signals;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

import javax.sql.DataSource;

/**
 * Reads the decision service's signals table (never writes to it) and records outcomes in this
 * service's own table, trading.signal_outcomes.
 *
 * <p>Timestamps in the decision service's tables are ISO-8601 text in UTC; PostgreSQL turns them
 * into proper types on the way in, so nothing here parses them.
 */
public final class SignalStore implements SignalSource {

    private static final Pattern IDENTIFIER = Pattern.compile("[a-z_][a-z0-9_]*");

    private final DataSource dataSource;
    private final String pendingSql;
    private final String recordSql;

    /** @param decisionSchema the schema of the decision service's tables, normally "public" */
    public SignalStore(DataSource dataSource, String decisionSchema) {
        if (decisionSchema == null || !IDENTIFIER.matcher(decisionSchema).matches()) {
            throw new IllegalArgumentException("not a plain schema name: " + decisionSchema);
        }
        this.dataSource = dataSource;
        String signals = decisionSchema + ".signals";
        this.pendingSql = """
                SELECT s.decision_id, s.event_id, s.isin, s.nse_symbol, s.action, s.entry, s.session_date,
                       s.confidence, s.move_size, s.horizon, s.news_time, s.decided_at
                FROM %s s
                WHERE NOT EXISTS (SELECT 1 FROM trading.signal_outcomes o WHERE o.decision_id = s.decision_id)
                ORDER BY s.id
                LIMIT ?""".formatted(signals);
        this.recordSql = """
                INSERT INTO trading.signal_outcomes
                    (decision_id, event_id, nse_symbol, action, entry, session_date, outcome, reason, signal_created_at)
                SELECT s.decision_id, s.event_id, s.nse_symbol, s.action, s.entry, CAST(s.session_date AS date),
                       ?, ?, CAST(s.created_at AS timestamptz)
                FROM %s s
                WHERE s.decision_id = ?
                ON CONFLICT (decision_id) DO NOTHING""".formatted(signals);
    }

    String pendingSql() {
        return pendingSql;
    }

    String recordSql() {
        return recordSql;
    }

    @Override
    public List<Signal> pending(int limit) throws SQLException {
        try (Connection connection = dataSource.getConnection();
             PreparedStatement statement = connection.prepareStatement(pendingSql)) {
            statement.setInt(1, limit);
            List<Signal> signals = new ArrayList<>();
            try (ResultSet rows = statement.executeQuery()) {
                while (rows.next()) {
                    signals.add(new Signal(
                            rows.getLong("decision_id"),
                            rows.getLong("event_id"),
                            rows.getString("isin"),
                            rows.getString("nse_symbol"),
                            rows.getString("action"),
                            rows.getString("entry"),
                            LocalDate.parse(rows.getString("session_date")),
                            rows.getObject("confidence", Integer.class),
                            rows.getString("move_size"),
                            rows.getString("horizon"),
                            rows.getString("news_time"),
                            rows.getString("decided_at")));
                }
            }
            return signals;
        }
    }

    @Override
    public boolean record(long decisionId, Outcome outcome) throws SQLException {
        try (Connection connection = dataSource.getConnection();
             PreparedStatement statement = connection.prepareStatement(recordSql)) {
            statement.setString(1, outcome.status().code());
            statement.setString(2, outcome.reason() == null ? null : outcome.reason().code());
            statement.setLong(3, decisionId);
            return statement.executeUpdate() == 1;
        }
    }
}
