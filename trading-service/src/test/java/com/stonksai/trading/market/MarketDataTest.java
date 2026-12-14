package com.stonksai.trading.market;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.Test;

import com.stonksai.trading.fakes.MovableClock;
import com.stonksai.trading.kite.TickData;

class MarketDataTest {

    static final LocalDate MONDAY = LocalDate.of(2026, 12, 14);
    static final long AXIS = 1510401L;

    final MarketData market = new MarketData(120);

    static Instant at(int hour, int minute, int second) {
        return MovableClock.at(MONDAY, hour, minute, second);
    }

    static void assertPrice(String expected, Optional<BigDecimal> actual) {
        assertTrue(actual.isPresent(), "expected " + expected + " but there was no price");
        assertEquals(0, new BigDecimal(expected).compareTo(actual.get()), "expected " + expected + " but was " + actual.get());
    }

    static TickData full(long token, double last, long volume, double bid, double ask) {
        return new TickData(token, last, volume, bid, 50L, ask, 75L, true, null);
    }

    void trade(int hour, int minute, int second, double price, long volumeToday) {
        market.onTick(TickData.quote(AXIS, price, volumeToday), at(hour, minute, second));
    }

    @Test
    void ticksBecomeMinuteBars() {
        trade(9, 30, 10, 100, 1000);
        trade(9, 30, 40, 101, 1500);
        trade(9, 31, 5, 99, 1700);
        trade(9, 31, 50, 100, 1700);
        List<Bar> bars = market.bars(AXIS);
        assertEquals(2, bars.size());
        assertEquals(new Bar(at(9, 30, 0), 100, 101, 100, 101, 500), bars.get(0));
        assertEquals(new Bar(at(9, 31, 0), 99, 100, 99, 100, 200), bars.get(1));
        assertEquals(at(9, 31, 50), market.lastTickAt());
    }

    @Test
    void thePriceAtAMomentIsTheCloseOfTheLastWholeMinuteBeforeIt() {
        trade(9, 30, 10, 100, 1000);
        trade(9, 30, 40, 101, 1500);
        trade(9, 31, 5, 99, 1700);
        trade(9, 31, 50, 100, 1700);
        assertTrue(market.priceAt(AXIS, at(9, 30, 30)).isEmpty());   // no whole minute yet
        assertPrice("101", market.priceAt(AXIS, at(9, 31, 0)));
        assertPrice("101", market.priceAt(AXIS, at(9, 31, 30)));      // 09:31 isn't over yet
        assertPrice("100", market.priceAt(AXIS, at(9, 32, 0)));
        assertPrice("100", market.priceAt(AXIS, at(9, 46, 59)));      // no trades since, but within 15 minutes
        assertTrue(market.priceAt(AXIS, at(9, 47, 1)).isEmpty());     // too stale to count
        assertTrue(market.priceAt(999L, at(9, 32, 0)).isEmpty());
    }

    @Test
    void fullModeTicksCarryTheBidAndAskUntilTheNextFullTick() {
        trade(9, 30, 10, 100, 1000);
        assertNull(market.latest(AXIS).orElseThrow().bid());
        market.onTick(full(AXIS, 100.5, 1200, 100.45, 100.55), at(9, 30, 20));
        trade(9, 30, 30, 100.6, 1300);  // a quote-mode tick (e.g. arriving before the mode change)
        LiveQuote quote = market.latest(AXIS).orElseThrow();
        assertEquals(0, new BigDecimal("100.6").compareTo(quote.lastPrice()));
        assertEquals(0, new BigDecimal("100.45").compareTo(quote.bid()));
        assertEquals(0, new BigDecimal("100.55").compareTo(quote.ask()));
        assertEquals(50L, quote.bidQuantity());
        assertEquals(75L, quote.askQuantity());
        assertEquals(at(9, 30, 20), quote.depthAt());
        assertEquals(at(9, 30, 30), quote.updatedAt());
        assertEquals(1300L, quote.volumeToday());
    }

    @Test
    void onlyTheLastBarsKeptStayInMemory() {
        MarketData small = new MarketData(3);
        for (int minute = 0; minute < 5; minute++) {
            small.onTick(TickData.quote(AXIS, 100 + minute, 1000L * minute), at(10, minute, 15));
        }
        List<Bar> bars = small.bars(AXIS);
        assertEquals(3, bars.size());
        assertEquals(at(10, 2, 0), bars.get(0).minute());
        assertTrue(small.priceAt(AXIS, at(10, 2, 0)).isEmpty());  // 10:01 was dropped
    }

    @Test
    void anInstrumentWithoutATradeYetHasNoBars() {
        trade(9, 15, 1, 0, 0);
        assertTrue(market.bars(AXIS).isEmpty());
        assertEquals(1, market.instrumentsWithData());
    }

    @Test
    void clearingForgetsEverything() {
        trade(9, 30, 10, 100, 1000);
        market.clear();
        assertTrue(market.latest(AXIS).isEmpty());
        assertNull(market.lastTickAt());
        assertEquals(0, market.instrumentsWithData());
    }
}
