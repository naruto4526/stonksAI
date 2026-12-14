package com.stonksai.trading.fakes;

import java.sql.SQLException;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import com.stonksai.trading.market.ReferenceData;
import com.stonksai.trading.market.UniverseStock;

/** The universe and holidays tables in memory. */
public final class FakeReferenceData implements ReferenceData {

    public volatile List<UniverseStock> universe = List.of(
            new UniverseStock("INE238A01034", "AXISBANK", "EQ", "Axis Bank Limited"),
            new UniverseStock("INE467B01029", "TCS", "EQ", "Tata Consultancy Services Limited"),
            new UniverseStock("INE217A01012", "ZUARIGLOB", "BE", "Zuari Global Limited"),
            new UniverseStock("INE000X00000", "GONE", "EQ", "A delisted company"));
    public volatile Map<LocalDate, String> holidays = new TreeMap<>(Map.of(LocalDate.of(2026, 12, 25), "Christmas"));
    public volatile SQLException failing;
    public volatile int reads;

    @Override
    public List<UniverseStock> universe() throws SQLException {
        reads++;
        if (failing != null) {
            throw failing;
        }
        return universe;
    }

    @Override
    public Map<LocalDate, String> holidays() throws SQLException {
        if (failing != null) {
            throw failing;
        }
        return holidays;
    }
}
