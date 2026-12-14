package com.stonksai.trading.market;

import java.math.BigDecimal;
import java.time.Instant;

/**
 * A stock's latest state from the live feed.
 *
 * @param bid best bid; null unless the stock is in full mode (it is once it has a signal)
 * @param depthAt when the bid and ask were last updated, or null
 * @param updatedAt when the last tick arrived
 */
public record LiveQuote(long token, BigDecimal lastPrice, long volumeToday, BigDecimal bid, Long bidQuantity,
                        BigDecimal ask, Long askQuantity, Instant depthAt, Instant updatedAt) {
}
