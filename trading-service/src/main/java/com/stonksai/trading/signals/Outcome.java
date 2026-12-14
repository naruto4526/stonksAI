package com.stonksai.trading.signals;

/**
 * What the trading service does with a signal: accept it (it waits for the paper broker, which
 * comes in phase 3) or skip it, with the reason.
 */
public record Outcome(Status status, SkipReason reason) {

    public enum Status {
        ACCEPTED("accepted"),
        SKIPPED("skipped");

        private final String code;

        Status(String code) {
            this.code = code;
        }

        /** What goes into trading.signal_outcomes.outcome. */
        public String code() {
            return code;
        }
    }

    public Outcome {
        if ((status == Status.SKIPPED) != (reason != null)) {
            throw new IllegalArgumentException("a skipped outcome needs a reason, an accepted one has none");
        }
    }

    public static Outcome accepted() {
        return new Outcome(Status.ACCEPTED, null);
    }

    public static Outcome skipped(SkipReason reason) {
        return new Outcome(Status.SKIPPED, reason);
    }

    public boolean isAccepted() {
        return status == Status.ACCEPTED;
    }

    /** For log lines: "accepted, waiting for the paper broker" or "skipped: long only: ...". */
    public String describe() {
        return isAccepted() ? "accepted, waiting for the paper broker" : "skipped: " + reason.description();
    }
}
