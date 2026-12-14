package com.stonksai.trading.market;

/** Where the live feed stands. The code goes into a signal snapshot when there are no prices. */
public enum FeedState {
    NOT_CONFIGURED("not_configured", "KITE_API_KEY and KITE_API_SECRET aren't set in .env"),
    NO_SESSION("no_session", "waiting for today's login at /kite/login"),
    NOT_TRADING_DAY("not_trading_day", "not a trading day"),
    BEFORE_HOURS("before_hours", "logged in; live prices start at the configured time"),
    AFTER_HOURS("after_hours", "the market has closed for the day"),
    STARTING("starting", "loading instruments and connecting"),
    CONNECTED("connected", "live"),
    DISCONNECTED("disconnected", "connection lost; reconnecting"),
    ERROR("error", "couldn't start; trying again shortly");

    private final String code;
    private final String description;

    FeedState(String code, String description) {
        this.code = code;
        this.description = description;
    }

    public String code() {
        return code;
    }

    public String description() {
        return description;
    }
}
