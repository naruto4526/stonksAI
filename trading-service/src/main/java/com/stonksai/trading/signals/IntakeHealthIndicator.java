package com.stonksai.trading.signals;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;

import org.springframework.boot.health.contributor.Health;
import org.springframework.boot.health.contributor.HealthIndicator;

/**
 * "intake" in /actuator/health: up while the intake loop has finished a full read recently.
 * The loop reads at least every poll interval (5 s), so a minute without one means it is stuck.
 */
public final class IntakeHealthIndicator implements HealthIndicator {

    private final SignalIntake intake;
    private final Clock clock;
    private final Duration healthyWithin;

    public IntakeHealthIndicator(SignalIntake intake, Clock clock, Duration healthyWithin) {
        this.intake = intake;
        this.clock = clock;
        this.healthyWithin = healthyWithin;
    }

    @Override
    public Health health() {
        if (!intake.isActive()) {
            return Health.down().withDetail("intake", "stopped").build();
        }
        Instant last = intake.lastCycle();
        if (last == null) {
            return Health.down().withDetail("intake", "no read finished yet").build();
        }
        Duration age = Duration.between(last, clock.instant());
        Health.Builder health = age.compareTo(healthyWithin) <= 0 ? Health.up() : Health.down();
        return health.withDetail("lastRead", last.toString())
                .withDetail("secondsAgo", age.toSeconds())
                .withDetail("recordedSinceStart", intake.recordedCount())
                .build();
    }
}
