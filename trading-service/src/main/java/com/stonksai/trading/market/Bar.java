package com.stonksai.trading.market;

import java.time.Instant;

/**
 * One minute of a stock's trading, built from live ticks.
 *
 * @param minute the start of the minute
 * @param volume shares traded in the minute (from the change in the day's cumulative volume)
 */
public record Bar(Instant minute, double open, double high, double low, double close, long volume) {

    public Instant end() {
        return minute.plusSeconds(60);
    }
}
