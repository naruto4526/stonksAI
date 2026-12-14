package com.stonksai.trading.signals;

/** Why a signal isn't traded. The code is what goes into trading.signal_outcomes.reason. */
public enum SkipReason {

    LONG_ONLY("long_only", "long only: sells aren't traded yet"),
    AFTER_HOURS("after_hours", "after hours: its trade would start at the next open"),
    EXPIRED("expired", "expired: its session closed before it was read"),
    UNKNOWN_ACTION("unknown_action", "an action other than buy or sell"),
    UNKNOWN_ENTRY("unknown_entry", "an entry other than today or next_open");

    private final String code;
    private final String description;

    SkipReason(String code, String description) {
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
