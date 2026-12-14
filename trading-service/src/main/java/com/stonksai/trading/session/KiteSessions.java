package com.stonksai.trading.session;

import java.sql.SQLException;
import java.time.Instant;
import java.util.Optional;

/** Where logins are kept: {@link JdbcKiteSessions} in trading.kite_session, a fake in tests. */
public interface KiteSessions {

    /** The newest login that hasn't ended and is still valid at {@code now}. */
    Optional<KiteSession> current(Instant now) throws SQLException;

    /** Stores a new login; any earlier one still open is ended as "replaced by a new login". */
    KiteSession save(String userId, String accessToken, Instant loggedInAt, Instant validUntil) throws SQLException;

    /** Ends a login before its time, e.g. when Kite rejects its token. */
    void end(long id, Instant at, String reason) throws SQLException;
}
