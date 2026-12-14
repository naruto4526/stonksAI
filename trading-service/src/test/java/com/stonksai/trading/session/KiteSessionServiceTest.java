package com.stonksai.trading.session;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.sql.SQLException;
import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalTime;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import com.stonksai.trading.fakes.FakeKiteApi;
import com.stonksai.trading.fakes.InMemoryKiteSessions;
import com.stonksai.trading.fakes.MovableClock;
import com.stonksai.trading.kite.KiteCallException;

class KiteSessionServiceTest {

    static final LocalDate MONDAY = LocalDate.of(2026, 12, 14);
    static final LocalDate TUESDAY = MONDAY.plusDays(1);

    final FakeKiteApi api = new FakeKiteApi();
    final InMemoryKiteSessions store = new InMemoryKiteSessions();
    final MovableClock clock = MovableClock.at(MONDAY, 8, 10);
    final List<KiteSession> announced = new CopyOnWriteArrayList<>();
    KiteSessionService sessions;

    @BeforeEach
    void setUp() {
        sessions = new KiteSessionService(api, store, clock, LocalTime.of(7, 30), true);
        sessions.onNewSession(announced::add);
    }

    @Test
    void aLoginLastsUntilTheNextMorningFlush() {
        assertEquals(MovableClock.at(TUESDAY, 7, 30, 0), sessions.validUntil(MovableClock.at(MONDAY, 8, 10, 0)));
        assertEquals(MovableClock.at(TUESDAY, 7, 30, 0), sessions.validUntil(MovableClock.at(MONDAY, 7, 30, 0)));
        assertEquals(MovableClock.at(TUESDAY, 7, 30, 0), sessions.validUntil(MovableClock.at(MONDAY, 23, 59, 0)));
        assertEquals(MovableClock.at(MONDAY, 7, 30, 0), sessions.validUntil(MovableClock.at(MONDAY, 7, 0, 0)));
    }

    @Test
    void loggingInStoresTheSessionAndAnnouncesIt() throws Exception {
        KiteSessionService.LoginResult result = sessions.login("request-1");
        assertEquals(List.of("request-1"), api.requestTokens);
        assertEquals("AB1234", result.session().userId());
        assertEquals("access-1", result.session().accessToken());
        assertEquals(MovableClock.at(TUESDAY, 7, 30, 0), result.session().validUntil());
        assertFalse(result.beforeIssue());
        assertEquals(result.session(), sessions.current().orElseThrow());
        assertEquals(List.of(result.session()), announced);
        assertFalse(result.session().toString().contains("access-1"));  // the token never goes into logs
    }

    @Test
    void theSessionEndsAtTheFlush() throws Exception {
        sessions.login("request-1");
        clock.set(TUESDAY, 7, 29);
        assertTrue(sessions.current().isPresent());
        clock.set(TUESDAY, 7, 30);
        assertTrue(sessions.current().isEmpty());
    }

    @Test
    void aLoginBefore0735IsFlaggedBecauseZerodhaFlushesIt() throws Exception {
        clock.set(MONDAY, 7, 32);
        KiteSessionService.LoginResult justAfterFlush = sessions.login("request-1");
        assertTrue(justAfterFlush.beforeIssue());

        clock.set(MONDAY, 7, 0);
        KiteSessionService.LoginResult early = sessions.login("request-2");
        assertTrue(early.beforeIssue());
        assertEquals(MovableClock.at(MONDAY, 7, 30, 0), early.session().validUntil());
        clock.set(MONDAY, 7, 31);
        assertTrue(sessions.current().isEmpty());

        clock.set(MONDAY, 7, 35);
        assertFalse(sessions.login("request-3").beforeIssue());
    }

    @Test
    void aNewLoginReplacesTheOldOne() throws Exception {
        sessions.login("request-1");
        clock.advance(Duration.ofMinutes(30));
        KiteSession second = sessions.login("request-2").session();
        assertEquals("replaced by a new login", store.rows.get(0).endReason);
        assertEquals("access-2", sessions.current().orElseThrow().accessToken());
        assertEquals(2, announced.size());
        assertEquals(second, announced.get(1));
    }

    @Test
    void invalidatingEndsTheSession() throws Exception {
        KiteSession session = sessions.login("request-1").session();
        sessions.invalidate(session, "Kite rejected the access token");
        assertTrue(sessions.current().isEmpty());
        assertEquals("Kite rejected the access token", store.rows.get(0).endReason);
    }

    @Test
    void aRefusedLoginStoresNothing() {
        api.loginFailure = new KiteCallException("Token is invalid or has expired.", true);
        KiteCallException error = assertThrows(KiteCallException.class, () -> sessions.login("old-token"));
        assertTrue(error.tokenRejected());
        assertTrue(store.rows.isEmpty());
        assertTrue(announced.isEmpty());
    }

    @Test
    void aFailingListenerDoesNotSpoilTheLogin() throws Exception {
        sessions.onNewSession(session -> {
            throw new IllegalStateException("listener broke");
        });
        sessions.login("request-1");
        assertTrue(sessions.current().isPresent());
    }

    @Test
    void aDatabaseErrorReadsAsNoSession() throws Exception {
        sessions.login("request-1");
        store.failing = new SQLException("connection refused");
        assertTrue(sessions.current().isEmpty());
    }

    @Test
    void withoutKeysThereIsNoLogin() {
        KiteSessionService unconfigured = new KiteSessionService(api, store, clock, LocalTime.of(7, 30), false);
        assertFalse(unconfigured.configured());
        assertThrows(IllegalStateException.class, unconfigured::loginUrl);
        assertThrows(IllegalStateException.class, () -> unconfigured.login("request-1"));
        assertTrue(api.requestTokens.isEmpty());
    }
}
