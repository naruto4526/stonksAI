package com.stonksai.trading.market;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Pattern;

import javax.sql.DataSource;

/** Reads the universe and holidays tables (read only: the decision service owns them). */
public final class JdbcReferenceData implements ReferenceData {

    private static final Pattern IDENTIFIER = Pattern.compile("[a-z_][a-z0-9_]*");

    private final DataSource dataSource;
    private final String universeSql;
    private final String holidaysSql;

    public JdbcReferenceData(DataSource dataSource, String decisionSchema) {
        if (decisionSchema == null || !IDENTIFIER.matcher(decisionSchema).matches()) {
            throw new IllegalArgumentException("not a plain schema name: " + decisionSchema);
        }
        this.dataSource = dataSource;
        this.universeSql = "SELECT isin, nse_symbol, series, company FROM " + decisionSchema + ".universe ORDER BY nse_symbol";
        this.holidaysSql = "SELECT day, name FROM " + decisionSchema + ".holidays";
    }

    @Override
    public List<UniverseStock> universe() throws SQLException {
        try (Connection connection = dataSource.getConnection();
             PreparedStatement statement = connection.prepareStatement(universeSql);
             ResultSet rows = statement.executeQuery()) {
            List<UniverseStock> stocks = new ArrayList<>();
            while (rows.next()) {
                stocks.add(new UniverseStock(rows.getString("isin"), rows.getString("nse_symbol"), rows.getString("series"),
                        rows.getString("company")));
            }
            return stocks;
        }
    }

    @Override
    public Map<LocalDate, String> holidays() throws SQLException {
        try (Connection connection = dataSource.getConnection();
             PreparedStatement statement = connection.prepareStatement(holidaysSql);
             ResultSet rows = statement.executeQuery()) {
            Map<LocalDate, String> days = new TreeMap<>();
            while (rows.next()) {
                days.put(LocalDate.parse(rows.getString("day")), rows.getString("name"));
            }
            return days;
        }
    }
}
