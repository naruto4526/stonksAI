package com.stonksai.trading.config;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.LocalTime;
import java.util.Objects;
import java.util.regex.Pattern;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.format.annotation.DateTimeFormat;

/**
 * The settings under "trading" in application.yml. Each can be overridden from the environment,
 * e.g. TRADING_INTAKE_POLLINTERVAL=10s.
 *
 * @param decisionSchema the PostgreSQL schema holding the decision service's tables (signals,
 *        universe, holidays)
 * @param intake how signals are picked up
 * @param kite the Kite Connect app, the daily login and the live prices
 * @param paper placeholders for the paper broker (phase 3); not used yet, see todo.md
 */
@ConfigurationProperties(prefix = "trading")
public record TradingProperties(String decisionSchema, Intake intake, Kite kite, Paper paper) {

    private static final Pattern IDENTIFIER = Pattern.compile("[a-z_][a-z0-9_]*");

    public TradingProperties {
        if (decisionSchema == null || !IDENTIFIER.matcher(decisionSchema).matches()) {
            throw new IllegalArgumentException("trading.decision-schema must be a plain schema name, got " + decisionSchema);
        }
        Objects.requireNonNull(intake, "trading.intake is missing");
        Objects.requireNonNull(kite, "trading.kite is missing");
        Objects.requireNonNull(paper, "trading.paper is missing");
    }

    /**
     * @param apiKey the Kite Connect app's key (KITE_API_KEY in .env); empty: no login, no prices
     * @param apiSecret the app's secret (KITE_API_SECRET in .env); never logged
     * @param tokenFlushAt when Zerodha flushes every access token each morning (India time): a
     *        login lasts until the next one
     * @param loginReminderFrom on a trading day without a session, the log reminds you from this time
     * @param feedFrom live prices start at this time on a trading day, once logged in
     * @param feedUntil and stop at this time
     * @param barsKept how many minutes of 1-minute bars to keep in memory per stock
     * @param snapshotWait how long a signal's snapshot waits for the stock's bid and ask
     */
    public record Kite(
            String apiKey,
            String apiSecret,
            @DateTimeFormat(pattern = "HH:mm") LocalTime tokenFlushAt,
            @DateTimeFormat(pattern = "HH:mm") LocalTime loginReminderFrom,
            @DateTimeFormat(pattern = "HH:mm") LocalTime feedFrom,
            @DateTimeFormat(pattern = "HH:mm") LocalTime feedUntil,
            int barsKept,
            Duration snapshotWait) {

        public Kite {
            apiKey = apiKey == null ? "" : apiKey.strip();
            apiSecret = apiSecret == null ? "" : apiSecret.strip();
            Objects.requireNonNull(tokenFlushAt, "trading.kite.token-flush-at is missing");
            Objects.requireNonNull(loginReminderFrom, "trading.kite.login-reminder-from is missing");
            Objects.requireNonNull(feedFrom, "trading.kite.feed-from is missing");
            Objects.requireNonNull(feedUntil, "trading.kite.feed-until is missing");
            Objects.requireNonNull(snapshotWait, "trading.kite.snapshot-wait is missing");
            if (!feedFrom.isBefore(feedUntil)) {
                throw new IllegalArgumentException("trading.kite.feed-from must be before feed-until");
            }
            if (barsKept < 1) {
                throw new IllegalArgumentException("trading.kite.bars-kept must be at least 1");
            }
        }

        /** Whether the key and secret are set; without them there is no login and no live prices. */
        public boolean configured() {
            return !apiKey.isEmpty() && !apiSecret.isEmpty() && !apiKey.startsWith("${") && !apiSecret.startsWith("${");
        }

        /** Never prints the secret. */
        @Override
        public String toString() {
            return "Kite[apiKey=" + (apiKey.isEmpty() ? "(not set)" : "(set)") + ", apiSecret="
                    + (apiSecret.isEmpty() ? "(not set)" : "(set)") + ", tokenFlushAt=" + tokenFlushAt + ", feed "
                    + feedFrom + "-" + feedUntil + "]";
        }
    }

    /**
     * @param pollInterval how often to look for signals without a NOTIFY; also the longest wait for one
     * @param batchSize how many signals to read per query
     * @param healthyWithin the health check fails when no intake cycle has finished within this time
     */
    public record Intake(Duration pollInterval, int batchSize, Duration healthyWithin) {
        public Intake {
            Objects.requireNonNull(pollInterval, "trading.intake.poll-interval is missing");
            Objects.requireNonNull(healthyWithin, "trading.intake.healthy-within is missing");
            if (pollInterval.isNegative() || pollInterval.isZero()) {
                throw new IllegalArgumentException("trading.intake.poll-interval must be positive");
            }
            if (batchSize < 1) {
                throw new IllegalArgumentException("trading.intake.batch-size must be at least 1");
            }
        }
    }

    /** Paper-trading placeholders, in rupees and percent, until the real values are decided. */
    public record Paper(
            BigDecimal capital,
            BigDecimal maxPerTrade,
            int maxOpenPositions,
            int maxTradesPerDay,
            BigDecimal dailyLossLimit,
            BigDecimal stopLossPercent,
            BigDecimal targetPercent,
            Duration timeStop,
            @DateTimeFormat(pattern = "HH:mm") LocalTime squareOffAt,
            @DateTimeFormat(pattern = "HH:mm") LocalTime latestEntryAt) {
    }
}
