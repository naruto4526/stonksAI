package com.stonksai.trading.session;

import java.time.Instant;
import java.util.Objects;

/**
 * A day's Kite login, as stored in trading.kite_session.
 *
 * @param validUntil the next morning flush after the login (Zerodha's, 07:30 India time)
 */
public record KiteSession(long id, String userId, String accessToken, Instant loggedInAt, Instant validUntil) {

    public KiteSession {
        Objects.requireNonNull(accessToken, "accessToken");
        Objects.requireNonNull(loggedInAt, "loggedInAt");
        Objects.requireNonNull(validUntil, "validUntil");
    }

    public boolean validAt(Instant now) {
        return now.isBefore(validUntil);
    }

    /** Never prints the token. */
    @Override
    public String toString() {
        return "KiteSession[id=" + id + ", userId=" + userId + ", loggedInAt=" + loggedInAt + ", validUntil=" + validUntil + "]";
    }
}
