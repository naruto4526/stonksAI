package com.stonksai.trading.signals;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Instant;
import java.time.LocalDate;

import org.junit.jupiter.api.Test;

import com.stonksai.trading.market.Market;

class IntakeRulesTest {

    static final LocalDate THURSDAY = LocalDate.of(2026, 12, 10);
    final IntakeRules rules = new IntakeRules();

    static Signal signal(long id, String action, String entry, LocalDate session) {
        return new Signal(id, 8000 + id, "INE238A01034", "AXISBANK", action, entry, session, 80, "medium",
                "intraday", "2026-12-10T04:10:00+00:00", "2026-12-10T04:11:05+00:00");
    }

    static Instant at(LocalDate day, int hour, int minute) {
        return day.atTime(hour, minute).atZone(Market.ZONE).toInstant();
    }

    @Test
    void aBuyForTodayIsAcceptedDuringItsSession() {
        Outcome outcome = rules.classify(signal(1, "buy", "today", THURSDAY), at(THURSDAY, 9, 41));
        assertEquals(Outcome.accepted(), outcome);
        assertTrue(outcome.isAccepted());
    }

    @Test
    void longOnlySkipsEverySell() {
        assertEquals(Outcome.skipped(SkipReason.LONG_ONLY), rules.classify(signal(1, "sell", "today", THURSDAY), at(THURSDAY, 9, 41)));
        assertEquals(Outcome.skipped(SkipReason.LONG_ONLY), rules.classify(signal(2, "sell", "next_open", THURSDAY), at(THURSDAY, 7, 0)));
    }

    @Test
    void afterHoursSignalsAreSkippedWhetherFiledInTheEveningOrBeforeTheOpen() {
        LocalDate friday = THURSDAY.plusDays(1);
        assertEquals(Outcome.skipped(SkipReason.AFTER_HOURS), rules.classify(signal(1, "buy", "next_open", friday), at(THURSDAY, 18, 30)));
        assertEquals(Outcome.skipped(SkipReason.AFTER_HOURS), rules.classify(signal(2, "buy", "next_open", THURSDAY), at(THURSDAY, 7, 49)));
    }

    @Test
    void aSignalReadAfterItsSessionClosedHasExpired() {
        Signal buy = signal(1, "buy", "today", THURSDAY);
        assertEquals(Outcome.accepted(), rules.classify(buy, at(THURSDAY, 15, 29)));
        assertEquals(Outcome.skipped(SkipReason.EXPIRED), rules.classify(buy, at(THURSDAY, 15, 30)));
        assertEquals(Outcome.skipped(SkipReason.EXPIRED), rules.classify(buy, at(THURSDAY.plusDays(1), 9, 20)));
    }

    @Test
    void anythingUnexpectedIsSkippedWithItsOwnReason() {
        assertEquals(Outcome.skipped(SkipReason.UNKNOWN_ACTION), rules.classify(signal(1, "hold", "today", THURSDAY), at(THURSDAY, 10, 0)));
        assertEquals(Outcome.skipped(SkipReason.UNKNOWN_ENTRY), rules.classify(signal(2, "buy", null, THURSDAY), at(THURSDAY, 10, 0)));
    }

    @Test
    void outcomesCarryTheCodesStoredInTheDatabase() {
        assertEquals("accepted", Outcome.accepted().status().code());
        assertEquals("skipped", Outcome.skipped(SkipReason.AFTER_HOURS).status().code());
        assertEquals("after_hours", SkipReason.AFTER_HOURS.code());
        assertEquals("skipped: long only: sells aren't traded yet", Outcome.skipped(SkipReason.LONG_ONLY).describe());
        assertThrows(IllegalArgumentException.class, () -> new Outcome(Outcome.Status.SKIPPED, null));
        assertThrows(IllegalArgumentException.class, () -> new Outcome(Outcome.Status.ACCEPTED, SkipReason.EXPIRED));
    }
}
