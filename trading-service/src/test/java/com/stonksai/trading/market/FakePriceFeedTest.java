package com.stonksai.trading.market;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.util.Optional;

import org.junit.jupiter.api.Test;

class FakePriceFeedTest {

    @Test
    void returnsTheLatestQuoteSetForASymbol() {
        FakePriceFeed feed = new FakePriceFeed();
        Instant now = Instant.parse("2026-12-10T04:11:00Z");
        assertTrue(feed.latest("AXISBANK").isEmpty());
        feed.set(new Quote("AXISBANK", new BigDecimal("1180.50"), new BigDecimal("1180.40"), new BigDecimal("1180.60"), 1_200_000, now));
        Quote later = new Quote("AXISBANK", new BigDecimal("1182.00"), null, null, 1_250_000, now.plusSeconds(60));
        feed.set(later);
        assertEquals(Optional.of(later), feed.latest("AXISBANK"));
        feed.clear();
        assertTrue(feed.latest("AXISBANK").isEmpty());
        assertThrows(NullPointerException.class, () -> new Quote(null, BigDecimal.ONE, null, null, 0, now));
    }

    @Test
    void theMarketClosesAt1530InIndia() {
        assertEquals(Instant.parse("2026-12-10T10:00:00Z"), Market.close(LocalDate.of(2026, 12, 10)));
    }
}
