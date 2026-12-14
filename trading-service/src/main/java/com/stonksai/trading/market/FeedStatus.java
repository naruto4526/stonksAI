package com.stonksai.trading.market;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;

/**
 * A summary of the live feed, for the status page and the health check.
 *
 * @param sessionUser the logged-in Zerodha client id, or null
 * @param sessionUntil when the login expires, or null
 * @param instrumentsDay the day of the instrument list in use, or null
 * @param subscribed instruments in the feed (universe stocks found, plus the Nifty)
 * @param missing universe symbols not in Kite's list
 * @param fullMode stocks in full mode (those with a signal today)
 */
public record FeedStatus(FeedState state, String sessionUser, Instant sessionUntil, LocalDate instrumentsDay,
                         int subscribed, List<String> missing, List<String> fullMode, int instrumentsWithData,
                         Instant lastTickAt, String lastError, int holidays) {
}
