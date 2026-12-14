package com.stonksai.trading.market;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.LocalDate;
import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.Test;

import com.stonksai.trading.fakes.FakeKiteApi;
import com.stonksai.trading.fakes.FakeReferenceData;

class InstrumentMapTest {

    static final LocalDate MONDAY = LocalDate.of(2026, 12, 14);

    final InstrumentMap map = InstrumentMap.build(FakeKiteApi.standardInstruments(), new FakeReferenceData().universe, MONDAY);

    @Test
    void kiteAddsTheSeriesToTheSymbolUnlessItIsEq() {
        assertEquals("AXISBANK", InstrumentMap.tradingsymbol("AXISBANK", "EQ"));
        assertEquals("AXISBANK", InstrumentMap.tradingsymbol("axisbank", null));
        assertEquals("ZUARIGLOB-BE", InstrumentMap.tradingsymbol("ZUARIGLOB", "BE"));
        assertEquals("VPFL-ST", InstrumentMap.tradingsymbol("VPFL", " st "));
    }

    @Test
    void universeStocksAreMatchedBySymbolAndSeries() {
        assertEquals(Optional.of(1510401L), map.token("AXISBANK"));
        assertEquals(Optional.of(1510401L), map.token("axisbank"));
        assertEquals(Optional.of(1446657L), map.token("ZUARIGLOB"));  // a BE stock, listed as ZUARIGLOB-BE
        assertEquals(List.of("GONE"), map.missing());
        assertEquals(3, map.universeFound());
        assertEquals(List.of(1510401L, 2953217L, 1446657L, 256265L), map.feedTokens());  // the universe, then the Nifty
        assertEquals(MONDAY, map.day());
    }

    @Test
    void theNiftyAndOnlyNseStocksAreKept() {
        assertEquals(Optional.of(256265L), map.niftyToken());
        assertEquals(Optional.of(InstrumentMap.NIFTY), map.symbol(256265L));
        assertEquals(Optional.of("AXISBANK"), map.symbol(1510401L));
        assertEquals(3, map.stocksListed());  // not NIFTY BANK, BSE's AXISBANK or the future
        assertTrue(map.token("AXISBANK26DECFUT").isEmpty());
        assertTrue(map.token(null).isEmpty());
    }

    @Test
    void aStockWhoseSeriesChangedIsStillFound() {
        InstrumentMap moved = InstrumentMap.build(FakeKiteApi.standardInstruments(),
                List.of(new UniverseStock("INE238A01034", "AXISBANK", "BE", "Axis Bank Limited")), MONDAY);
        assertEquals(Optional.of(1510401L), moved.token("AXISBANK"));
        assertTrue(moved.missing().isEmpty());
    }

    @Test
    void aSymbolOutsideTheUniverseIsFoundInTheWholeList() {
        InstrumentMap small = InstrumentMap.build(FakeKiteApi.standardInstruments(), List.of(), MONDAY);
        assertEquals(Optional.of(2953217L), small.token("TCS"));
        assertEquals(List.of(256265L), small.feedTokens());
        assertEquals(Optional.of("TCS"), small.symbol(2953217L));
    }
}
