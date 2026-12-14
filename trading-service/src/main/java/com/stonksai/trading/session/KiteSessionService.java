package com.stonksai.trading.session;

import java.sql.SQLException;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZonedDateTime;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.Consumer;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.stonksai.trading.kite.KiteApi;
import com.stonksai.trading.kite.KiteCallException;
import com.stonksai.trading.kite.KiteLogin;
import com.stonksai.trading.market.Market;

/**
 * The day's Kite login: starts it (the login page), finishes it (the redirect back), keeps it in
 * the database so a restart during the day needs no new login, and ends it when Kite rejects it.
 *
 * <p>Zerodha flushes every access token each morning at 07:30 and issues new ones from 07:35. A
 * login therefore lasts until the next 07:30; one made before 07:35 is flushed at once, and the
 * page says so.
 */
public class KiteSessionService {

    private static final Logger log = LoggerFactory.getLogger(KiteSessionService.class);

    /** What a finished login produced. */
    public record LoginResult(KiteSession session, boolean beforeIssue) {
    }

    private final KiteApi api;
    private final KiteSessions sessions;
    private final Clock clock;
    private final LocalTime flushAt;
    private final boolean configured;
    private final List<Consumer<KiteSession>> listeners = new CopyOnWriteArrayList<>();

    public KiteSessionService(KiteApi api, KiteSessions sessions, Clock clock, LocalTime flushAt, boolean configured) {
        this.api = api;
        this.sessions = sessions;
        this.clock = clock;
        this.flushAt = flushAt;
        this.configured = configured;
    }

    /** Whether KITE_API_KEY and KITE_API_SECRET are set. */
    public boolean configured() {
        return configured;
    }

    public String loginUrl() {
        if (!configured) {
            throw new IllegalStateException("KITE_API_KEY and KITE_API_SECRET aren't set");
        }
        return api.loginUrl();
    }

    /** Called with each new session, after it is stored (the feed starts from it). */
    public void onNewSession(Consumer<KiteSession> listener) {
        listeners.add(listener);
    }

    /** The valid session, if any. A database error counts as none, and is logged. */
    public Optional<KiteSession> current() {
        try {
            return sessions.current(clock.instant());
        } catch (SQLException e) {
            log.warn("Couldn't read the Kite session: {}", e.getMessage());
            return Optional.empty();
        }
    }

    /** Finishes a login with the request token Zerodha sent to the redirect URL. */
    public LoginResult login(String requestToken) throws KiteCallException, SQLException {
        if (!configured) {
            throw new IllegalStateException("KITE_API_KEY and KITE_API_SECRET aren't set");
        }
        KiteLogin login = api.createSession(requestToken);
        Instant now = clock.instant();
        KiteSession session = sessions.save(login.userId(), login.accessToken(), now, validUntil(now));
        boolean beforeIssue = now.atZone(Market.ZONE).toLocalTime().isBefore(flushAt.plusMinutes(5));
        log.info("Kite login: {} until {}", session.userId(), session.validUntil().atZone(Market.ZONE));
        for (Consumer<KiteSession> listener : listeners) {
            try {
                listener.accept(session);
            } catch (RuntimeException e) {
                log.warn("A new-session listener failed", e);
            }
        }
        return new LoginResult(session, beforeIssue);
    }

    /** Ends the current session, e.g. when Kite rejects its token. */
    public void invalidate(KiteSession session, String reason) {
        try {
            sessions.end(session.id(), clock.instant(), reason);
            log.warn("Kite session for {} ended: {}. Log in again at /kite/login.", session.userId(), reason);
        } catch (SQLException e) {
            log.warn("Couldn't end the Kite session: {}", e.getMessage());
        }
    }

    /** The next flush after {@code loggedInAt}: today's if it's still ahead, else tomorrow's. */
    public Instant validUntil(Instant loggedInAt) {
        ZonedDateTime at = loggedInAt.atZone(Market.ZONE);
        LocalDate day = at.toLocalTime().isBefore(flushAt) ? at.toLocalDate() : at.toLocalDate().plusDays(1);
        return day.atTime(flushAt).atZone(Market.ZONE).toInstant();
    }
}
