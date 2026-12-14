package com.stonksai.trading.kite;

/**
 * One row of Kite's instrument list.
 *
 * @param token the number the live feed and the candles API use for it (unique for the day)
 * @param tradingsymbol NSE's symbol, with the series appended unless it is EQ ("AXISBANK",
 *        "ZUARIGLOB-BE"); for indices, the index name ("NIFTY 50")
 * @param segment "NSE" for stocks, "INDICES" for indices
 * @param instrumentType "EQ" for stocks
 */
public record KiteInstrument(long token, String exchange, String tradingsymbol, String name, String segment,
                             String instrumentType) {
}
