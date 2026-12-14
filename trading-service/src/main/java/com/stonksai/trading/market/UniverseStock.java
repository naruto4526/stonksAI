package com.stonksai.trading.market;

/** A stock the decider covers, from the decision service's universe table. */
public record UniverseStock(String isin, String nseSymbol, String series, String company) {
}
