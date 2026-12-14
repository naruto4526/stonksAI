package com.stonksai.trading.signals;

import java.time.LocalDate;
import java.util.Objects;

/**
 * One row of the decision service's signals table: a live buy or sell decision.
 *
 * @param decisionId the decision's id, unique: the key that makes intake idempotent
 * @param action "buy" or "sell"
 * @param entry "today" (tradable now) or "next_open" (filed after the close or before the open)
 * @param sessionDate the session the trade belongs to
 * @param newsTime when the filing was made (ISO-8601, UTC), as the decision service wrote it
 * @param decidedAt when the decision was finished (ISO-8601, UTC)
 */
public record Signal(
        long decisionId,
        long eventId,
        String isin,
        String nseSymbol,
        String action,
        String entry,
        LocalDate sessionDate,
        Integer confidence,
        String moveSize,
        String horizon,
        String newsTime,
        String decidedAt) {

    public static final String BUY = "buy";
    public static final String SELL = "sell";
    public static final String TODAY = "today";
    public static final String NEXT_OPEN = "next_open";

    public Signal {
        Objects.requireNonNull(action, "action");
        Objects.requireNonNull(sessionDate, "sessionDate");
    }
}
