package com.stonksai.trading.fakes;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;

import com.stonksai.trading.market.Market;

/** A clock in India's time zone that tests move by hand. */
public final class MovableClock extends Clock {

    private volatile Instant now;

    public MovableClock(Instant now) {
        this.now = now;
    }

    /** At a local time in India. */
    public static MovableClock at(LocalDate day, int hour, int minute) {
        return new MovableClock(at(day, hour, minute, 0));
    }

    public static Instant at(LocalDate day, int hour, int minute, int second) {
        return day.atTime(hour, minute, second).atZone(Market.ZONE).toInstant();
    }

    public void set(Instant instant) {
        now = instant;
    }

    public void set(LocalDate day, int hour, int minute) {
        now = at(day, hour, minute, 0);
    }

    public void advance(Duration duration) {
        now = now.plus(duration);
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
