package com.stonksai.trading.web;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalTime;
import java.util.List;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.ResponseEntity;

import com.stonksai.trading.config.TradingProperties;
import com.stonksai.trading.fakes.FakeKiteApi;
import com.stonksai.trading.fakes.FakeReferenceData;
import com.stonksai.trading.fakes.FakeTickFeed;
import com.stonksai.trading.fakes.InMemoryKiteSessions;
import com.stonksai.trading.fakes.MovableClock;
import com.stonksai.trading.kite.KiteCallException;
import com.stonksai.trading.market.FeedManager;
import com.stonksai.trading.market.MarketData;
import com.stonksai.trading.session.KiteSessionService;

class KiteControllerTest {

    static final LocalDate MONDAY = LocalDate.of(2026, 12, 14);

    final FakeKiteApi api = new FakeKiteApi();
    final InMemoryKiteSessions store = new InMemoryKiteSessions();
    final MovableClock clock = MovableClock.at(MONDAY, 8, 10);
    KiteSessionService sessions;
    FeedManager feeds;
    KiteController controller;

    static TradingProperties.Kite settings(boolean configured) {
        return new TradingProperties.Kite(configured ? "key" : "", configured ? "secret" : "", LocalTime.of(7, 30),
                LocalTime.of(8, 45), LocalTime.of(9, 0), LocalTime.of(15, 35), 120, Duration.ofMillis(200));
    }

    KiteController controller(boolean configured) {
        sessions = new KiteSessionService(api, store, clock, LocalTime.of(7, 30), configured);
        feeds = new FeedManager(sessions, api, new FakeReferenceData(), FakeTickFeed::new, new MarketData(10), clock,
                settings(configured));
        return new KiteController(sessions, feeds, clock);
    }

    @BeforeEach
    void setUp() {
        controller = controller(true);
    }

    static int status(ResponseEntity<String> response) {
        return response.getStatusCode().value();
    }

    @Test
    void loginSendsYouToZerodha() {
        ResponseEntity<String> response = controller.login();
        assertEquals(302, status(response));
        assertEquals(URI.create(api.loginUrl()), response.getHeaders().getLocation());
        assertEquals(URI.create("/kite/status"), controller.home().getHeaders().getLocation());
    }

    @Test
    void withoutKeysTheLoginPageSaysWhatToSet() {
        KiteController unconfigured = controller(false);
        ResponseEntity<String> response = unconfigured.login();
        assertEquals(503, status(response));
        assertTrue(response.getBody().contains("KITE_API_KEY"));
        assertEquals(503, status(unconfigured.callback("request-1", "success")));
        assertTrue(api.requestTokens.isEmpty());
    }

    @Test
    void theRedirectBackFinishesTheLogin() {
        ResponseEntity<String> response = controller.callback(" request-1 ", "success");
        assertEquals(200, status(response));
        assertEquals(List.of("request-1"), api.requestTokens);
        assertTrue(response.getBody().contains("<b>AB1234</b>"), response.getBody());
        assertTrue(response.getBody().contains("07:30 on Tue 15 Dec"), response.getBody());
        assertFalse(response.getBody().contains("access-1"));  // the token is never shown
        assertFalse(response.getBody().contains("after 07:35"));
        assertEquals(1, store.rows.size());
    }

    @Test
    void aLoginBefore0735IsWarnedAbout() {
        clock.set(MONDAY, 7, 32);
        ResponseEntity<String> response = controller.callback("request-1", "success");
        assertTrue(response.getBody().contains("Log in again after 07:35"), response.getBody());
    }

    @Test
    void anUnfinishedLoginSaysSoSafely() {
        ResponseEntity<String> response = controller.callback(null, "<script>alert(1)</script>");
        assertEquals(400, status(response));
        assertFalse(response.getBody().contains("<script>"));
        assertTrue(response.getBody().contains("&lt;script&gt;"));
        assertEquals(400, status(controller.callback("  ", "success")));
        assertTrue(api.requestTokens.isEmpty());
    }

    @Test
    void aRefusedLoginSaysWhy() {
        api.loginFailure = new KiteCallException("Logging in failed: Token is invalid or has expired.", true);
        ResponseEntity<String> response = controller.callback("old-token", "success");
        assertEquals(502, status(response));
        assertTrue(response.getBody().contains("Token is invalid or has expired."));
        assertTrue(store.rows.isEmpty());
    }

    @Test
    void theStatusPageShowsTheLoginAndTheFeed() throws Exception {
        String before = controller.status().getBody();
        assertTrue(before.contains("log in"), before);
        sessions.login("request-1");
        clock.set(MONDAY, 9, 0);
        feeds.check();
        String after = controller.status().getBody();
        assertTrue(after.contains("AB1234, until 07:30 on Tue 15 Dec"), after);
        assertTrue(after.contains("4 in the feed (2026-12-14); not in Kite's list: GONE"), after);
    }

    @Test
    void htmlIsEscaped() {
        assertEquals("&lt;a href=&quot;x&quot;&gt;Tom &amp; Jerry&#39;s&lt;/a&gt;", KiteController.escape("<a href=\"x\">Tom & Jerry's</a>"));
    }
}
