package com.stonksai.trading.market;

import java.util.Optional;

/** What a signal's snapshot needs from the live feed; {@link FeedManager} provides it. */
public interface LiveMarket {

    /** Whether ticks are flowing now. */
    boolean live();

    /** Why not, when not live. */
    FeedState state();

    /** Puts a stock in full mode (bid and ask) and returns its token, if Kite's list has it. */
    Optional<Long> focus(String nseSymbol);

    Optional<Long> niftyToken();
}
