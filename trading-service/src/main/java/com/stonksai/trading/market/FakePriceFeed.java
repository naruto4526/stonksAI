package com.stonksai.trading.market;

import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

/** Prices set by hand: the feed for tests, and for the service until the Kite feed exists. */
public final class FakePriceFeed implements PriceFeed {

    private final Map<String, Quote> quotes = new ConcurrentHashMap<>();

    /** Sets (or replaces) a stock's latest quote. */
    public void set(Quote quote) {
        quotes.put(quote.nseSymbol(), quote);
    }

    public void clear() {
        quotes.clear();
    }

    @Override
    public Optional<Quote> latest(String nseSymbol) {
        return Optional.ofNullable(quotes.get(nseSymbol));
    }
}
