package com.stonksai.trading.market;

import java.util.Optional;

/**
 * Live prices, held in memory. Phase 1 adds the Kite WebSocket feed for the Nifty 500 and the
 * Nifty; until then, and in tests, {@link FakePriceFeed} stands in.
 */
public interface PriceFeed {

    /** The latest quote for an NSE symbol, if the feed has one. */
    Optional<Quote> latest(String nseSymbol);
}
