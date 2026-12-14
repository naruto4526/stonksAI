package com.stonksai.trading.market;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.sql.SQLException;
import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalTime;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.BooleanSupplier;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import com.stonksai.trading.config.TradingProperties;
import com.stonksai.trading.fakes.FakeKiteApi;
import com.stonksai.trading.fakes.FakeReferenceData;
import com.stonksai.trading.fakes.FakeTickFeed;
import com.stonksai.trading.fakes.InMemoryKiteSessions;
import com.stonksai.trading.fakes.MovableClock;
import com.stonksai.trading.kite.KiteCallException;
import com.stonksai.trading.kite.TickData;
import com.stonksai.trading.kite.TickFeed;
import com.stonksai.trading.session.KiteSessionService;

class FeedManagerTest {

    static final LocalDate MONDAY = LocalDate.of(2026, 12, 14);
    static final LocalDate CHRISTMAS = LocalDate.of(2026, 12, 25);
    static final List<Long> QUOTE_TOKENS = List.of(1510401L, 2953217L, 1446657L, 256265L);

    final MovableClock clock = MovableClock.at(MONDAY, 8, 10);
    final FakeKiteApi api = new FakeKiteApi();
    final InMemoryKiteSessions store = new InMemoryKiteSessions();
    final FakeReferenceData reference = new FakeReferenceData();
    final MarketData market = new MarketData(120);
    final List<FakeTickFeed> feeds = new CopyOnWriteArrayList<>();
    volatile RuntimeException nextStartFailure;
    KiteSessionService sessions;
    FeedManager manager;

    static TradingProperties.Kite settings(boolean configured) {
        return new TradingProperties.Kite(configured ? "key" : "", configured ? "secret" : "", LocalTime.of(7, 30),
                LocalTime.of(8, 45), LocalTime.of(9, 0), LocalTime.of(15, 35), 120, Duration.ofMillis(200));
    }

    FeedManager manager(TradingProperties.Kite settings) {
        return new FeedManager(sessions, api, reference, () -> {
            FakeTickFeed feed = new FakeTickFeed();
            feed.startFailure = nextStartFailure;
            nextStartFailure = null;
            feeds.add(feed);
            return feed;
        }, market, clock, settings);
    }

    @BeforeEach
    void setUp() {
        sessions = new KiteSessionService(api, store, clock, LocalTime.of(7, 30), true);
        manager = manager(settings(true));
    }

    @AfterEach
    void tearDown() {
        manager.stop();
    }

    FakeTickFeed feed() {
        return feeds.get(feeds.size() - 1);
    }

    /** Logged in at 08:10, checked at 09:00, Kite accepted the connection. */
    void liveAtNine() throws Exception {
        sessions.login("request-1");
        clock.set(MONDAY, 9, 0);
        manager.check();
        feed().connect();
    }

    static boolean waitFor(BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(5).toNanos();
        while (System.nanoTime() < deadline) {
            if (condition.getAsBoolean()) {
                return true;
            }
            Thread.sleep(10);
        }
        return condition.getAsBoolean();
    }

    @Test
    void withoutKeysNothingHappens() {
        FeedManager unconfigured = manager(settings(false));
        unconfigured.check();
        assertEquals(FeedState.NOT_CONFIGURED, unconfigured.state());
        assertTrue(api.instrumentCalls.isEmpty());
        assertTrue(feeds.isEmpty());
        assertEquals(0, reference.reads);
    }

    @Test
    void withoutALoginNothingStarts() {
        clock.set(MONDAY, 9, 30);
        manager.check();
        assertEquals(FeedState.NO_SESSION, manager.state());
        assertTrue(feeds.isEmpty());
        assertNull(manager.status().sessionUser());
        assertFalse(manager.live());
    }

    @Test
    void loggedInBeforeNineItWaits() throws Exception {
        sessions.login("request-1");
        manager.check();
        assertEquals(FeedState.BEFORE_HOURS, manager.state());
        assertTrue(feeds.isEmpty());
        assertEquals("AB1234", manager.status().sessionUser());
    }

    @Test
    void atNineItLoadsTheInstrumentsAndSubscribesInQuoteMode() throws Exception {
        sessions.login("request-1");
        clock.set(MONDAY, 9, 0);
        manager.check();
        assertEquals(List.of("access-1/NSE"), api.instrumentCalls);
        assertEquals("access-1", feed().accessToken);
        assertEquals(FeedState.STARTING, manager.state());

        feed().connect();
        assertEquals(FeedState.CONNECTED, manager.state());
        assertTrue(manager.live());
        assertEquals(QUOTE_TOKENS, feed().tokensIn(TickFeed.Mode.QUOTE));
        assertTrue(feed().tokensIn(TickFeed.Mode.FULL).isEmpty());

        FeedStatus status = manager.status();
        assertEquals(4, status.subscribed());
        assertEquals(List.of("GONE"), status.missing());
        assertEquals(MONDAY, status.instrumentsDay());
        assertEquals(1, status.holidays());

        clock.advance(Duration.ofSeconds(15));
        manager.check();  // nothing more to do
        assertEquals(1, feeds.size());
        assertEquals(1, api.instrumentCalls.size());
    }

    @Test
    void ticksGoIntoTheMarketData() throws Exception {
        liveAtNine();
        clock.set(MONDAY, 9, 0);
        feed().send(TickData.quote(1510401L, 1180.5, 1000), TickData.quote(256265L, 24110.2, 0));
        assertEquals(0, new java.math.BigDecimal("1180.5").compareTo(market.latest(1510401L).orElseThrow().lastPrice()));
        assertEquals(Optional.of(256265L), manager.niftyToken());
        assertEquals(Optional.of(1510401L), manager.token("AXISBANK"));
        assertEquals(2, manager.status().instrumentsWithData());
    }

    @Test
    void focusPutsAStockInFullModeAndKeepsItThereAfterAReconnect() throws Exception {
        liveAtNine();
        assertEquals(Optional.of(2953217L), manager.focus("TCS"));
        assertEquals(List.of(2953217L), feed().tokensIn(TickFeed.Mode.FULL));
        manager.focus("TCS");
        assertEquals(1, feed().tokensIn(TickFeed.Mode.FULL).size());  // already in full mode
        assertEquals(List.of("TCS"), manager.status().fullMode());

        feed().drop();
        assertEquals(FeedState.DISCONNECTED, manager.state());
        assertFalse(manager.live());
        assertEquals(Optional.of(1510401L), manager.focus("AXISBANK"));  // while disconnected: sent on reconnect
        feed().connect();
        assertEquals(FeedState.CONNECTED, manager.state());
        assertTrue(feed().tokensIn(TickFeed.Mode.FULL).containsAll(List.of(2953217L, 1510401L)));
        assertEquals(QUOTE_TOKENS.size() * 2, feed().tokensIn(TickFeed.Mode.QUOTE).size());  // quote sent again too
        assertTrue(manager.focus("NOSUCHSTOCK").isEmpty());
    }

    /**
     * 14 Dec 2026: the computer slept for two and a half hours; on waking the client reconnected by
     * itself, but the last event it passed on was "disconnected" while prices kept arriving.
     */
    @Test
    void pricesAfterADisconnectMeanItIsLiveAgain() throws Exception {
        liveAtNine();
        clock.set(MONDAY, 14, 10);
        feed().drop();
        assertEquals(FeedState.DISCONNECTED, manager.state());
        assertFalse(manager.live());
        manager.focus("TCS");  // while down: nothing sent yet
        assertTrue(feed().tokensIn(TickFeed.Mode.FULL).isEmpty());

        feed().connected = true;  // the client's own reconnect, with no "connected" event
        feed().send(TickData.quote(1510401L, 1180.5, 1000));
        assertEquals(FeedState.CONNECTED, manager.state());
        assertTrue(manager.live());
        assertEquals(List.of(2953217L), feed().tokensIn(TickFeed.Mode.FULL));  // full mode restored
        assertEquals(QUOTE_TOKENS.size() * 2, feed().tokensIn(TickFeed.Mode.QUOTE).size());  // quote sent again

        feed().send(TickData.quote(1510401L, 1181.0, 1100));
        assertEquals(QUOTE_TOKENS.size() * 2, feed().tokensIn(TickFeed.Mode.QUOTE).size());  // only once
        assertEquals(1, feeds.size());
    }

    @Test
    void aSilentFeedIsReplacedWhileTheMarketIsOpen() throws Exception {
        liveAtNine();
        clock.set(MONDAY, 10, 0);
        feed().send(TickData.quote(1510401L, 1180.5, 1000));
        clock.advance(Duration.ofSeconds(119));
        manager.check();
        assertEquals(1, feeds.size());  // under two minutes: left alone

        clock.advance(Duration.ofSeconds(1));
        manager.check();
        assertEquals(2, feeds.size());
        assertTrue(feeds.get(0).stopped);
        assertEquals("access-1", feed().accessToken);
        assertEquals(FeedState.STARTING, manager.state());
        assertTrue(manager.status().lastError().startsWith("no prices for 2 min; opened a new connection (10:02:00)"),
                manager.status().lastError());

        clock.advance(Duration.ofSeconds(119));  // the new connection gets its own two minutes
        manager.check();
        assertEquals(2, feeds.size());
        feed().connect();
        feed().send(TickData.quote(1510401L, 1182.0, 1200));
        clock.advance(Duration.ofSeconds(119));
        manager.check();
        assertEquals(2, feeds.size());  // prices arrived: fine
        clock.advance(Duration.ofSeconds(1));
        manager.check();
        assertEquals(3, feeds.size());
    }

    @Test
    void quietSpellsBeforeTheOpenAndAtTheCloseAreLeftAlone() throws Exception {
        liveAtNine();  // 09:00: the pre-open can be quiet for minutes
        clock.set(MovableClock.at(MONDAY, 9, 15, 59));
        manager.check();
        assertEquals(1, feeds.size());
        clock.set(MONDAY, 9, 16);
        manager.check();
        assertEquals(2, feeds.size());  // nothing since 09:00 and the market is open: replaced

        feed().connect();
        clock.set(MONDAY, 15, 26);
        feed().send(TickData.quote(1510401L, 1180.5, 1000));
        clock.set(MONDAY, 15, 29);
        manager.check();
        assertEquals(2, feeds.size());  // three minutes quiet, but at the close
        assertFalse(feed().stopped);
    }

    @Test
    void beforeTheInstrumentsAreLoadedNothingCanBeFocused() {
        assertTrue(manager.focus("TCS").isEmpty());
        assertTrue(manager.token("TCS").isEmpty());
        assertTrue(manager.niftyToken().isEmpty());
    }

    @Test
    void itStopsAtTheClose() throws Exception {
        liveAtNine();
        clock.set(MONDAY, 15, 34);
        manager.check();
        assertFalse(feed().stopped);
        clock.set(MONDAY, 15, 35);
        manager.check();
        assertTrue(feed().stopped);
        assertEquals(FeedState.AFTER_HOURS, manager.state());
    }

    @Test
    void noFeedOnWeekendsOrHolidays() throws Exception {
        clock.set(CHRISTMAS, 9, 30);  // a Friday, and in the holidays table
        sessions.login("request-1");
        manager.check();
        assertEquals(FeedState.NOT_TRADING_DAY, manager.state());
        clock.set(LocalDate.of(2026, 12, 26), 10, 0);  // Saturday; that login has expired, so log in again
        sessions.login("request-2");
        manager.check();
        assertEquals(FeedState.NOT_TRADING_DAY, manager.state());
        assertTrue(feeds.isEmpty());
        assertTrue(api.instrumentCalls.isEmpty());
    }

    @Test
    void aRejectedTokenEndsTheLogin() throws Exception {
        api.instrumentsFailure = new KiteCallException("Incorrect `api_key` or `access_token`.", true);
        sessions.login("request-1");
        clock.set(MONDAY, 9, 5);
        manager.check();
        assertEquals("Kite rejected the access token", store.rows.get(0).endReason);
        assertTrue(sessions.current().isEmpty());
        assertEquals(FeedState.NO_SESSION, manager.state());
        assertTrue(feeds.isEmpty());
    }

    @Test
    void otherFailuresAreTriedAgain() throws Exception {
        api.instrumentsFailure = new KiteCallException("Gateway timed out", false);
        sessions.login("request-1");
        clock.set(MONDAY, 9, 5);
        manager.check();
        assertEquals(FeedState.ERROR, manager.state());
        assertTrue(manager.status().lastError().contains("Gateway timed out"));
        assertTrue(sessions.current().isPresent());

        api.instrumentsFailure = null;
        nextStartFailure = new IllegalStateException("network unreachable");
        manager.check();
        assertEquals(FeedState.ERROR, manager.state());
        assertTrue(feeds.get(0).stopped);

        manager.check();
        assertEquals(2, feeds.size());
        feed().connect();
        assertEquals(FeedState.CONNECTED, manager.state());
    }

    @Test
    void aNewLoginRestartsTheFeedWithTheNewToken() throws Exception {
        liveAtNine();
        FakeTickFeed first = feed();
        sessions.login("request-2");
        manager.check();
        assertTrue(first.stopped);
        assertEquals("access-2", feed().accessToken);
        first.send(TickData.quote(1510401L, 1.0, 1));  // a late tick from the old feed is ignored
        assertTrue(market.latest(1510401L).isEmpty());
    }

    @Test
    void eachDayStartsAfresh() throws Exception {
        liveAtNine();
        feed().send(TickData.quote(1510401L, 1180.5, 1000));
        manager.focus("TCS");
        LocalDate tuesday = MONDAY.plusDays(1);
        clock.set(tuesday, 8, 0);
        manager.check();
        assertEquals(FeedState.NO_SESSION, manager.state());  // Monday's login was flushed at 07:30
        assertTrue(feeds.get(0).stopped);
        sessions.login("request-2");
        clock.set(tuesday, 9, 0);
        manager.check();
        assertEquals(2, api.instrumentCalls.size());
        assertEquals(tuesday, manager.status().instrumentsDay());
        assertTrue(market.latest(1510401L).isEmpty());  // yesterday's prices are gone
        assertTrue(manager.status().fullMode().isEmpty());
        assertEquals(2, reference.reads);  // the universe and holidays are read once a day
    }

    @Test
    void withoutTheReferenceTablesItStillRuns() throws Exception {
        reference.failing = new SQLException("relation \"public.universe\" does not exist");
        liveAtNine();
        assertTrue(manager.status().lastError() != null);
        assertEquals(List.of(256265L), feed().tokensIn(TickFeed.Mode.QUOTE));  // the Nifty only
    }

    @Test
    void aLoginStartsTheFeedRightAway() throws Exception {
        clock.set(MONDAY, 9, 30);
        manager.start();
        assertTrue(waitFor(() -> manager.state() == FeedState.NO_SESSION));
        sessions.login("request-1");
        assertTrue(waitFor(() -> !feeds.isEmpty()));
        assertEquals("access-1", feed().accessToken);
        manager.stop();
        assertTrue(feed().stopped);
        assertFalse(manager.isRunning());
    }
}
