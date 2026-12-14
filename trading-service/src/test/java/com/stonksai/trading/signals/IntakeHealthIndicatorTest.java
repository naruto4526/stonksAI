package com.stonksai.trading.signals;

import static com.stonksai.trading.signals.IntakeRulesTest.THURSDAY;
import static com.stonksai.trading.signals.IntakeRulesTest.at;
import static com.stonksai.trading.signals.SignalIntakeTest.waitFor;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.health.contributor.Health;
import org.springframework.boot.health.contributor.Status;

import com.stonksai.trading.config.TradingProperties;
import com.stonksai.trading.market.Market;

class IntakeHealthIndicatorTest {

    /** A clock the test moves by hand. */
    static final class MovableClock extends Clock {
        volatile Instant now;

        MovableClock(Instant now) {
            this.now = now;
        }

        @Override
        public ZoneId getZone() {
            return Market.ZONE;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }

        @Override
        public Instant instant() {
            return now;
        }
    }

    final MovableClock clock = new MovableClock(at(THURSDAY, 9, 41));
    // An hour-long poll interval: after its first read the loop waits, so lastCycle stays put.
    final SignalIntake intake = new SignalIntake(FakeChannel::new, new FakeSource(), new IntakeRules(), clock,
            new TradingProperties.Intake(Duration.ofHours(1), 10, Duration.ofSeconds(60)), code -> { });
    final IntakeHealthIndicator indicator = new IntakeHealthIndicator(intake, clock, Duration.ofSeconds(60));

    @AfterEach
    void tearDown() {
        intake.stop();
    }

    @Test
    void downBeforeStarting() {
        Health health = indicator.health();
        assertEquals(Status.DOWN, health.getStatus());
        assertEquals("stopped", health.getDetails().get("intake"));
    }

    @Test
    void upWhileReadsAreRecentAndDownWhenTheyStop() throws Exception {
        intake.start();
        assertTrue(waitFor(() -> intake.lastCycle() != null));
        clock.now = clock.now.plusSeconds(30);
        Health health = indicator.health();
        assertEquals(Status.UP, health.getStatus());
        assertEquals(30L, health.getDetails().get("secondsAgo"));

        clock.now = clock.now.plusSeconds(60);
        assertEquals(Status.DOWN, indicator.health().getStatus());

        intake.stop();
        assertEquals("stopped", indicator.health().getDetails().get("intake"));
    }
}
