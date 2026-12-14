package com.stonksai.trading.market;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

import com.stonksai.trading.kite.KiteInstrument;

/**
 * Kite's instrument numbers for the day: every NSE stock by trading symbol, the universe's
 * stocks (what the feed subscribes to), and the NIFTY 50 index.
 *
 * <p>Kite's list has no ISINs, so stocks are matched by NSE symbol. Kite appends the series to
 * the symbol unless it is EQ ("ZUARIGLOB-BE"), so the universe's series picks the right row.
 */
public final class InstrumentMap {

    public static final String NIFTY = "NIFTY 50";

    private final LocalDate day;
    private final Map<String, Long> byTradingsymbol;
    private final Map<Long, String> symbolByToken;
    private final Map<String, Long> universe;
    private final List<String> missing;
    private final Long niftyToken;

    private InstrumentMap(LocalDate day, Map<String, Long> byTradingsymbol, Map<Long, String> symbolByToken,
                          Map<String, Long> universe, List<String> missing, Long niftyToken) {
        this.day = day;
        this.byTradingsymbol = byTradingsymbol;
        this.symbolByToken = symbolByToken;
        this.universe = universe;
        this.missing = missing;
        this.niftyToken = niftyToken;
    }

    public static InstrumentMap build(List<KiteInstrument> instruments, List<UniverseStock> stocks, LocalDate day) {
        Map<String, Long> byTradingsymbol = new HashMap<>();
        Map<Long, String> symbolByToken = new HashMap<>();
        Long nifty = null;
        for (KiteInstrument instrument : instruments) {
            if (!"NSE".equals(instrument.exchange()) || instrument.tradingsymbol() == null) {
                continue;
            }
            if ("INDICES".equals(instrument.segment())) {
                if (NIFTY.equals(instrument.tradingsymbol())) {
                    nifty = instrument.token();
                    symbolByToken.put(instrument.token(), NIFTY);
                }
            } else if ("NSE".equals(instrument.segment()) && "EQ".equals(instrument.instrumentType())) {
                byTradingsymbol.put(instrument.tradingsymbol().toUpperCase(Locale.ROOT), instrument.token());
            }
        }
        Map<String, Long> universe = new LinkedHashMap<>();
        List<String> missing = new ArrayList<>();
        for (UniverseStock stock : stocks) {
            String symbol = stock.nseSymbol().toUpperCase(Locale.ROOT);
            Long token = byTradingsymbol.get(tradingsymbol(symbol, stock.series()));
            if (token == null) {
                token = byTradingsymbol.get(symbol);  // the series may have changed since the list was saved
            }
            if (token == null) {
                missing.add(symbol);
            } else {
                universe.put(symbol, token);
                symbolByToken.put(token, symbol);
            }
        }
        return new InstrumentMap(day, byTradingsymbol, symbolByToken, universe, missing, nifty);
    }

    /** Kite's trading symbol: the NSE symbol, plus "-" and the series unless it is EQ. */
    public static String tradingsymbol(String symbol, String series) {
        if (series == null || series.isBlank() || "EQ".equalsIgnoreCase(series.strip())) {
            return symbol.toUpperCase(Locale.ROOT);
        }
        return symbol.toUpperCase(Locale.ROOT) + "-" + series.strip().toUpperCase(Locale.ROOT);
    }

    /** The day Kite's list was downloaded for. */
    public LocalDate day() {
        return day;
    }

    /** A stock's token: the universe's match first, then the plain symbol (EQ). */
    public Optional<Long> token(String nseSymbol) {
        if (nseSymbol == null) {
            return Optional.empty();
        }
        String symbol = nseSymbol.toUpperCase(Locale.ROOT);
        Long token = universe.get(symbol);
        return Optional.ofNullable(token != null ? token : byTradingsymbol.get(symbol));
    }

    public Optional<String> symbol(long token) {
        String symbol = symbolByToken.get(token);
        if (symbol == null) {
            for (Map.Entry<String, Long> entry : byTradingsymbol.entrySet()) {
                if (entry.getValue() == token) {
                    return Optional.of(entry.getKey());
                }
            }
        }
        return Optional.ofNullable(symbol);
    }

    public Optional<Long> niftyToken() {
        return Optional.ofNullable(niftyToken);
    }

    /** What the feed subscribes to in quote mode: the universe's stocks and the Nifty. */
    public List<Long> feedTokens() {
        List<Long> tokens = new ArrayList<>(universe.values());
        if (niftyToken != null) {
            tokens.add(niftyToken);
        }
        return tokens;
    }

    public int universeFound() {
        return universe.size();
    }

    /** Universe symbols Kite's list doesn't have (renamed, suspended or delisted). */
    public List<String> missing() {
        return Collections.unmodifiableList(missing);
    }

    public int stocksListed() {
        return byTradingsymbol.size();
    }
}
