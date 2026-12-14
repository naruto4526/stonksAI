package com.stonksai.trading.market;

import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZoneId;

/** NSE's trading hours, in India's time zone. */
public final class Market {

    public static final ZoneId ZONE = ZoneId.of("Asia/Kolkata");
    public static final LocalTime OPEN = LocalTime.of(9, 15);
    public static final LocalTime CLOSE = LocalTime.of(15, 30);

    private Market() {
    }

    /** The moment a session's market closes. */
    public static Instant close(LocalDate session) {
        return session.atTime(CLOSE).atZone(ZONE).toInstant();
    }
}
