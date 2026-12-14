package com.stonksai.trading.kite;

/**
 * A Kite Connect call failed. {@link #tokenRejected()} means Kite refused the access token or the
 * request token (expired, flushed, or logged out elsewhere): a new login is needed.
 */
public class KiteCallException extends Exception {

    private static final long serialVersionUID = 1L;

    private final boolean tokenRejected;

    public KiteCallException(String message, boolean tokenRejected, Throwable cause) {
        super(message, cause);
        this.tokenRejected = tokenRejected;
    }

    public KiteCallException(String message, boolean tokenRejected) {
        this(message, tokenRejected, null);
    }

    public boolean tokenRejected() {
        return tokenRejected;
    }
}
