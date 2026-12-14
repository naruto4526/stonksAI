package com.stonksai.trading.kite;

import java.util.Objects;

/** A successful login: the Zerodha client id and the day's access token. */
public record KiteLogin(String userId, String accessToken) {

    public KiteLogin {
        Objects.requireNonNull(accessToken, "accessToken");
    }

    /** Never prints the token. */
    @Override
    public String toString() {
        return "KiteLogin[userId=" + userId + "]";
    }
}
