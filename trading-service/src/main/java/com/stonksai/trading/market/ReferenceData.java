package com.stonksai.trading.market;

import java.sql.SQLException;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/** The decision service's reference tables, which its init rewrites from data/securities. */
public interface ReferenceData {

    List<UniverseStock> universe() throws SQLException;

    /** NSE trading holidays (weekends aren't listed). */
    Map<LocalDate, String> holidays() throws SQLException;
}
