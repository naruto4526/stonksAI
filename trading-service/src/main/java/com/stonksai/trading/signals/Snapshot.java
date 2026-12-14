package com.stonksai.trading.signals;

import java.math.BigDecimal;
import java.time.Instant;

/**
 * The market around a signal when it arrived: one row of trading.signal_snapshots.
 *
 * @param status "ok" (price, bid and ask), "no_depth" (price but no bid or ask in time),
 *        "no_price" (no tick in time), "unknown_symbol" (not in Kite's list), or why the feed wasn't
 *        live: "no_session", "not_trading_day", "before_hours", "after_hours", "starting",
 *        "disconnected", "error", "not_configured"
 * @param quoteAt when the stock's last tick arrived
 * @param priceAtNews the close of the last whole minute before the filing (from the bars in memory)
 * @param priceAtDecision the same, before the decision was made
 * @param niftyLast the Nifty 50 now; niftyAtNews and niftyAtDecision as for the stock
 */
public record Snapshot(long decisionId, Instant takenAt, String status, String nseSymbol, Long instrumentToken,
                       BigDecimal lastPrice, BigDecimal bid, BigDecimal ask, Long bidQuantity, Long askQuantity,
                       Long volumeToday, Instant quoteAt, BigDecimal priceAtNews, BigDecimal priceAtDecision,
                       BigDecimal niftyLast, BigDecimal niftyAtNews, BigDecimal niftyAtDecision, String note) {

    /** A snapshot without prices, saying why. */
    public static Snapshot without(Signal signal, Instant takenAt, String status, Long token, String note) {
        return new Snapshot(signal.decisionId(), takenAt, status, signal.nseSymbol(), token, null, null, null, null, null,
                null, null, null, null, null, null, null, note);
    }
}
