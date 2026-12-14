package com.stonksai.trading.signals;

import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.sql.Types;
import java.time.Instant;
import java.time.ZoneOffset;

import javax.sql.DataSource;

/** Snapshots in trading.signal_snapshots, one per signal. */
public final class JdbcSnapshots implements Snapshots {

    static final String INSERT = """
            INSERT INTO trading.signal_snapshots
                (decision_id, taken_at, status, nse_symbol, instrument_token, last_price, bid, ask, bid_quantity,
                 ask_quantity, volume_today, quote_at, price_at_news, price_at_decision, nifty_last, nifty_at_news,
                 nifty_at_decision, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (decision_id) DO NOTHING""";

    private final DataSource dataSource;

    public JdbcSnapshots(DataSource dataSource) {
        this.dataSource = dataSource;
    }

    @Override
    public boolean save(Snapshot s) throws SQLException {
        try (Connection connection = dataSource.getConnection();
             PreparedStatement statement = connection.prepareStatement(INSERT)) {
            int i = 1;
            statement.setLong(i++, s.decisionId());
            setTime(statement, i++, s.takenAt());
            statement.setString(i++, s.status());
            statement.setString(i++, s.nseSymbol());
            setLong(statement, i++, s.instrumentToken());
            setPrice(statement, i++, s.lastPrice());
            setPrice(statement, i++, s.bid());
            setPrice(statement, i++, s.ask());
            setLong(statement, i++, s.bidQuantity());
            setLong(statement, i++, s.askQuantity());
            setLong(statement, i++, s.volumeToday());
            setTime(statement, i++, s.quoteAt());
            setPrice(statement, i++, s.priceAtNews());
            setPrice(statement, i++, s.priceAtDecision());
            setPrice(statement, i++, s.niftyLast());
            setPrice(statement, i++, s.niftyAtNews());
            setPrice(statement, i++, s.niftyAtDecision());
            statement.setString(i, s.note());
            return statement.executeUpdate() == 1;
        }
    }

    private static void setLong(PreparedStatement statement, int index, Long value) throws SQLException {
        if (value == null) {
            statement.setNull(index, Types.BIGINT);
        } else {
            statement.setLong(index, value);
        }
    }

    private static void setPrice(PreparedStatement statement, int index, BigDecimal value) throws SQLException {
        if (value == null) {
            statement.setNull(index, Types.NUMERIC);
        } else {
            statement.setBigDecimal(index, value);
        }
    }

    private static void setTime(PreparedStatement statement, int index, Instant value) throws SQLException {
        if (value == null) {
            statement.setNull(index, Types.TIMESTAMP_WITH_TIMEZONE);
        } else {
            statement.setObject(index, value.atOffset(ZoneOffset.UTC));
        }
    }
}
