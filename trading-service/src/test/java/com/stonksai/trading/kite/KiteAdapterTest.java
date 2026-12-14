package com.stonksai.trading.kite;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

import com.zerodhatech.models.Depth;
import com.zerodhatech.models.Tick;
import com.zerodhatech.ticker.KiteTicker;

/** The two classes that touch Zerodha's client: how they read its errors and its ticks. */
class KiteAdapterTest {

    /** Named like the client's own, which is what the check looks at. */
    static final class TokenException extends Exception {
        private static final long serialVersionUID = 1L;

        TokenException(String message) {
            super(message);
        }
    }

    @Test
    void tokenProblemsMeanLogInAgain() {
        KiteCallException token = OfficialKiteApi.failure("Logging in", new TokenException("Token is invalid or has expired."));
        assertTrue(token.tokenRejected());
        assertEquals("Logging in failed: Token is invalid or has expired.", token.getMessage());
        assertTrue(OfficialKiteApi.failure("Downloading", new RuntimeException("Incorrect `api_key` or `access_token`.")).tokenRejected());
        assertFalse(OfficialKiteApi.failure("Downloading", new IOException("timeout")).tokenRejected());
        assertEquals("Downloading failed: IOException", OfficialKiteApi.failure("Downloading", new IOException()).getMessage());
    }

    static Depth level(double price, int quantity) {
        Depth depth = new Depth();
        depth.setPrice(price);
        depth.setQuantity(quantity);
        depth.setOrders(3);
        return depth;
    }

    static Tick tick(long token, double price, long volume) {
        Tick tick = new Tick();
        tick.setInstrumentToken(token);
        tick.setLastTradedPrice(price);
        tick.setVolumeTradedToday(volume);
        return tick;
    }

    @Test
    void aFullTickBringsTheBestBidAndAsk() {
        Tick tick = tick(1510401L, 1180.5, 123_456L);
        Map<String, ArrayList<Depth>> depth = new HashMap<>();
        depth.put("buy", new ArrayList<>(List.of(level(1180.4, 25), level(1180.35, 100))));
        depth.put("sell", new ArrayList<>(List.of(level(1180.6, 40))));
        tick.setMarketDepth(depth);
        tick.setTickTimestamp(Date.from(Instant.parse("2026-12-14T04:10:00Z")));
        TickData data = KiteTickerFeed.convert(tick);
        assertTrue(data.full());
        assertEquals(1510401L, data.token());
        assertEquals(1180.5, data.lastPrice());
        assertEquals(123_456L, data.volumeToday());
        assertEquals(1180.4, data.bid());
        assertEquals(25L, data.bidQuantity());
        assertEquals(1180.6, data.ask());
        assertEquals(40L, data.askQuantity());
        assertEquals(Instant.parse("2026-12-14T04:10:00Z"), data.exchangeTime());
    }

    @Test
    void aQuoteTickHasNoBidOrAsk() {
        TickData data = KiteTickerFeed.convert(tick(256265L, 24110.2, 0));
        assertFalse(data.full());
        assertNull(data.bid());
        assertNull(data.ask());
        assertNull(data.exchangeTime());
    }

    @Test
    void anEmptySideHasNoPrice() {
        Tick tick = tick(1510401L, 1180.5, 1);
        Map<String, ArrayList<Depth>> depth = new HashMap<>();
        depth.put("buy", new ArrayList<>(List.of(level(0, 0))));
        depth.put("sell", new ArrayList<>());
        tick.setMarketDepth(depth);
        TickData data = KiteTickerFeed.convert(tick);
        assertTrue(data.full());
        assertNull(data.bid());
        assertNull(data.ask());
    }

    /** Runs against the real client in the Maven build, which refused -1 ("for ever") on 14 Dec. */
    @Test
    void theClientAcceptsTheReconnectionSettings() {
        KiteTicker ticker = new KiteTicker("an-access-token", "an-api-key");  // doesn't connect
        assertEquals(List.of(), KiteTickerFeed.configureReconnection(ticker));
    }
}
