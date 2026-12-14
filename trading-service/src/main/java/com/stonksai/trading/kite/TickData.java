package com.stonksai.trading.kite;

import java.time.Instant;

/**
 * One tick from the live feed, in the trader's own terms. In quote mode there is no depth, so
 * the bid and ask fields are null; in full mode they are the best price on each side, when there
 * is one.
 *
 * @param volumeToday the day's traded volume so far (cumulative, as Kite sends it)
 * @param exchangeTime the exchange's time stamp (full mode only), else null
 */
public record TickData(long token, double lastPrice, long volumeToday, Double bid, Long bidQuantity, Double ask,
                       Long askQuantity, boolean full, Instant exchangeTime) {

    /** A quote-mode tick: price and volume only. */
    public static TickData quote(long token, double lastPrice, long volumeToday) {
        return new TickData(token, lastPrice, volumeToday, null, null, null, null, false, null);
    }
}
