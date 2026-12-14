package com.stonksai.trading.market;

import java.time.Clock;
import java.time.Duration;

import org.springframework.boot.health.contributor.Health;
import org.springframework.boot.health.contributor.HealthIndicator;

/**
 * "kite" in /actuator/health: the login and the live feed, for information. Always UP: a missing
 * login is a reminder, not a fault, and DOWN would only mark the container unhealthy.
 */
public final class KiteHealthIndicator implements HealthIndicator {

    private final FeedManager feeds;
    private final Clock clock;

    public KiteHealthIndicator(FeedManager feeds, Clock clock) {
        this.feeds = feeds;
        this.clock = clock;
    }

    @Override
    public Health health() {
        FeedStatus s = feeds.status();
        Health.Builder health = Health.up()
                .withDetail("feed", s.state().code())
                .withDetail("login", s.sessionUser() == null ? "none" : s.sessionUser())
                .withDetail("subscribed", s.subscribed())
                .withDetail("fullMode", s.fullMode().size());
        if (s.lastTickAt() != null) {
            health.withDetail("lastTickSecondsAgo", Duration.between(s.lastTickAt(), clock.instant()).toSeconds());
        }
        return health.build();
    }
}
