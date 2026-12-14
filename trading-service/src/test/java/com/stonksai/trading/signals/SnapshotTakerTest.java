package com.stonksai.trading.signals;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.junit.jupiter.api.Test;

import com.stonksai.trading.fakes.MovableClock;
import com.stonksai.trading.kite.TickData;
import com.stonksai.trading.market.FeedState;
import com.stonksai.trading.market.LiveMarket;
import com.stonksai.trading.market.MarketData;

class SnapshotTakerTest {

    static final LocalDate MONDAY = LocalDate.of(2026, 12, 14);
    static final long AXIS = 1510401L;
    static final long NIFTY = 256265L;

    /** The feed as the snapshot sees it. */
    static final class FakeLive implements LiveMarket {
        boolean live = true;
        FeedState state = FeedState.CONNECTED;
        final Map<String, Long> tokens = new HashMap<>(Map.of("AXISBANK", AXIS));
        final List<String> focused = new ArrayList<>();

        @Override
        public boolean live() {
            return live;
        }

        @Override
        public FeedState state() {
            return state;
        }

        @Override
        public Optional<Long> focus(String nseSymbol) {
            focused.add(nseSymbol);
            return Optional.ofNullable(tokens.get(nseSymbol));
        }

        @Override
        public Optional<Long> niftyToken() {
            return Optional.of(NIFTY);
        }
    }

    static final class FakeSnapshots implements Snapshots {
        final List<Snapshot> saved = new ArrayList<>();

        @Override
        public synchronized boolean save(Snapshot snapshot) throws SQLException {
            if (saved.stream().anyMatch(s -> s.decisionId() == snapshot.decisionId())) {
                return false;
            }
            return saved.add(snapshot);
        }
    }

    final MovableClock clock = MovableClock.at(MONDAY, 9, 41);
    final FakeLive feed = new FakeLive();
    final MarketData market = new MarketData(120);
    final FakeSnapshots snapshots = new FakeSnapshots();
    final SnapshotTaker taker = new SnapshotTaker(feed, market, snapshots, clock, Duration.ofMillis(200), Runnable::run);

    /** Filed at 09:35:20 and decided at 09:40:45, India time. */
    static Signal signal(long id, String symbol) {
        return new Signal(id, 8000 + id, "INE238A01034", symbol, "buy", "today", MONDAY, 80, "medium", "intraday",
                "2026-12-14T04:05:20+00:00", "2026-12-14T04:10:45.123456+00:00");
    }

    static Instant at(int hour, int minute, int second) {
        return MovableClock.at(MONDAY, hour, minute, second);
    }

    /** AXISBANK and the Nifty trading through the morning. */
    void morning() {
        int[][] minutes = {{9, 34, 100}, {9, 35, 101}, {9, 39, 102}, {9, 40, 103}};
        for (int[] m : minutes) {
            market.onTick(TickData.quote(AXIS, m[2], 1000L * m[1]), at(m[0], m[1], 10));
            market.onTick(TickData.quote(NIFTY, 24000 + m[2], 0), at(m[0], m[1], 10));
        }
    }

    static void assertPrice(String expected, BigDecimal actual) {
        assertTrue(actual != null, "expected " + expected + " but there was no price");
        assertEquals(0, new BigDecimal(expected).compareTo(actual), "expected " + expected + " but was " + actual);
    }

    @Test
    void aLiveSnapshotHasThePriceBidAskAndTheEarlierPrices() {
        morning();
        market.onTick(new TickData(AXIS, 103.2, 41_000, 103.15, 40L, 103.25, 60L, true, null), clock.instant());
        Snapshot s = taker.take(signal(7, "AXISBANK"));
        assertEquals("ok", s.status());
        assertEquals(List.of("AXISBANK"), feed.focused);  // into full mode
        assertEquals(AXIS, s.instrumentToken());
        assertPrice("103.2", s.lastPrice());
        assertPrice("103.15", s.bid());
        assertPrice("103.25", s.ask());
        assertEquals(40L, s.bidQuantity());
        assertEquals(41_000L, s.volumeToday());
        assertPrice("100", s.priceAtNews());       // 09:34 closed before the 09:35:20 filing
        assertPrice("102", s.priceAtDecision());   // 09:39 closed before the 09:40:45 decision
        assertPrice("24103", s.niftyLast());
        assertPrice("24100", s.niftyAtNews());
        assertPrice("24102", s.niftyAtDecision());
        assertEquals(clock.instant(), s.quoteAt());
    }

    @Test
    void withoutBidAndAskInTimeItSaysSo() {
        morning();
        long started = System.nanoTime();
        Snapshot s = taker.take(signal(7, "AXISBANK"));
        assertTrue(Duration.ofNanos(System.nanoTime() - started).toMillis() >= 150);  // it waited
        assertEquals("no_depth", s.status());
        assertPrice("103", s.lastPrice());
        assertNull(s.bid());
        assertPrice("100", s.priceAtNews());
    }

    @Test
    void withoutAnyTickItSaysSo() {
        Snapshot s = taker.take(signal(7, "AXISBANK"));
        assertEquals("no_price", s.status());
        assertNull(s.lastPrice());
        assertNull(s.priceAtNews());
        assertNull(s.niftyLast());
    }

    @Test
    void whenTheFeedIsntLiveTheSnapshotSaysWhy() {
        feed.live = false;
        for (FeedState state : List.of(FeedState.NO_SESSION, FeedState.AFTER_HOURS, FeedState.NOT_TRADING_DAY)) {
            feed.state = state;
            Snapshot s = taker.take(signal(7, "AXISBANK"));
            assertEquals(state.code(), s.status());
            assertEquals(state.description(), s.note());
            assertNull(s.lastPrice());
            assertNull(s.instrumentToken());
        }
        assertTrue(feed.focused.isEmpty());
    }

    @Test
    void aSymbolKiteDoesntListIsNoted() {
        Snapshot s = taker.take(signal(7, "NOSUCHSTOCK"));
        assertEquals("unknown_symbol", s.status());
        assertEquals("NOSUCHSTOCK", s.nseSymbol());
    }

    @Test
    void eachSignalIsSavedOnce() {
        taker.recorded(signal(7, "AXISBANK"), Outcome.accepted());
        taker.recorded(signal(7, "AXISBANK"), Outcome.accepted());
        taker.recorded(signal(8, "NOSUCHSTOCK"), Outcome.skipped(SkipReason.LONG_ONLY));
        assertEquals(2, snapshots.saved.size());
        assertEquals(7L, snapshots.saved.get(0).decisionId());
    }

    @Test
    void timesFromTheDecisionServiceAreRead() {
        assertEquals(at(9, 35, 20), SnapshotTaker.parse("2026-12-14T04:05:20+00:00"));
        assertEquals(at(9, 35, 20).plusMillis(123), SnapshotTaker.parse(" 2026-12-14T04:05:20.123+00:00 "));
        assertNull(SnapshotTaker.parse("not a time"));
        assertNull(SnapshotTaker.parse(null));
        assertNull(SnapshotTaker.parse(""));
    }

    @Test
    void theLogLineSaysWhatWasSeen() {
        morning();
        market.onTick(new TickData(AXIS, 103.2, 41_000, 103.15, 40L, 103.25, 60L, true, null), clock.instant());
        assertEquals("snapshot #7  AXISBANK  -> ok: last 103.2, bid 103.15, ask 103.25; at news 100.0, at decision 102.0; Nifty 24103.0",
                SnapshotTaker.describe(taker.take(signal(7, "AXISBANK"))));
        feed.live = false;
        feed.state = FeedState.NO_SESSION;
        String line = SnapshotTaker.describe(taker.take(signal(8, "AXISBANK")));
        assertTrue(line.startsWith("snapshot #8  AXISBANK  -> no_session ("), line);
        assertFalse(line.contains("null"));
    }
}
