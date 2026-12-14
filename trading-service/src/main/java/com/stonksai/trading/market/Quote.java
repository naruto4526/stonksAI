package com.stonksai.trading.market;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.Objects;

/**
 * A stock's latest price, best bid and ask, and the day's traded volume so far.
 *
 * @param nseSymbol the NSE symbol, e.g. AXISBANK
 */
public record Quote(String nseSymbol, BigDecimal last, BigDecimal bid, BigDecimal ask, long volume, Instant at) {

    public Quote {
        Objects.requireNonNull(nseSymbol, "nseSymbol");
        Objects.requireNonNull(last, "last");
        Objects.requireNonNull(at, "at");
    }
}
