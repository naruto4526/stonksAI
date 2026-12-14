package com.stonksai.trading.signals;

import static com.stonksai.trading.signals.IntakeRulesTest.THURSDAY;
import static com.stonksai.trading.signals.IntakeRulesTest.at;
import static com.stonksai.trading.signals.IntakeRulesTest.signal;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.BooleanSupplier;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import com.stonksai.trading.config.TradingProperties;
import com.stonksai.trading.market.Market;

class SignalIntakeTest {

    final FakeSource source = new FakeSource();
    final FakeChannel channel = new FakeChannel();
    final List<Integer> exits = new CopyOnWriteArrayList<>();
    SignalIntake intake;

    @BeforeEach
    void setUp() {
        intake = intake(Duration.ofMillis(50));
    }

    SignalIntake intake(Duration pollInterval) {
        return new SignalIntake(() -> channel, source, new IntakeRules(), Clock.fixed(at(THURSDAY, 9, 41), Market.ZONE),
                new TradingProperties.Intake(pollInterval, 2, Duration.ofSeconds(60)), exits::add);
    }

    @AfterEach
    void tearDown() {
        intake.stop();
    }

    static boolean waitFor(BooleanSupplier condition) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(5).toNanos();
        while (System.nanoTime() < deadline) {
            if (condition.getAsBoolean()) {
                return true;
            }
            Thread.sleep(10);
        }
        return condition.getAsBoolean();
    }

    @Test
    void eachSignalGetsOneOutcome() throws Exception {
        source.add(signal(1, "buy", "today", THURSDAY), signal(2, "sell", "today", THURSDAY),
                signal(3, "buy", "next_open", THURSDAY), signal(4, "buy", "today", THURSDAY.minusDays(1)),
                signal(5, "buy", "today", THURSDAY));
        assertEquals(5, intake.intakeOnce());  // three reads of at most 2
        assertEquals(Outcome.accepted(), source.outcome(1));
        assertEquals(Outcome.skipped(SkipReason.LONG_ONLY), source.outcome(2));
        assertEquals(Outcome.skipped(SkipReason.AFTER_HOURS), source.outcome(3));
        assertEquals(Outcome.skipped(SkipReason.EXPIRED), source.outcome(4));
        assertEquals(Outcome.accepted(), source.outcome(5));
        assertEquals(0, intake.intakeOnce());
        assertEquals(5, intake.recordedCount());
    }

    @Test
    void signalsAnotherProcessRecordedAreNotCountedAndDoNotLoopForever() throws Exception {
        source.add(signal(1, "buy", "today", THURSDAY), signal(2, "buy", "today", THURSDAY));
        source.outcomes.put(1L, Outcome.skipped(SkipReason.EXPIRED));
        source.outcomes.put(2L, Outcome.skipped(SkipReason.EXPIRED));
        source.raced.add(1L);
        source.raced.add(2L);
        assertEquals(0, intake.intakeOnce());
        assertEquals(Outcome.skipped(SkipReason.EXPIRED), source.outcome(1));  // the first outcome stays
    }

    @Test
    void startTakesTheLockListensAndPicksUpSignalsInTheBackground() throws Exception {
        source.add(signal(1, "buy", "today", THURSDAY));
        intake = intake(Duration.ofHours(1));  // so only a NOTIFY can wake it
        intake.start();
        assertTrue(intake.isRunning());
        assertTrue(channel.locked);
        assertEquals(List.of(SignalIntake.CHANNEL), channel.listening);
        assertTrue(waitFor(() -> source.outcome(1) != null));
        assertTrue(waitFor(() -> intake.lastCycle() != null));

        source.add(signal(2, "sell", "today", THURSDAY));
        channel.notifyNow();
        assertTrue(waitFor(() -> source.outcome(2) != null));
        assertEquals(Outcome.skipped(SkipReason.LONG_ONLY), source.outcome(2));

        intake.stop();  // interrupts the hour-long wait
        assertFalse(intake.isRunning());
        assertFalse(intake.isActive());
        assertTrue(channel.closed);
        assertEquals(List.of(), exits);
    }

    @Test
    void theRegularCheckFindsSignalsWithoutANotify() throws Exception {
        intake.start();
        assertTrue(waitFor(() -> intake.lastCycle() != null));
        source.add(signal(7, "buy", "today", THURSDAY));
        assertTrue(waitFor(() -> source.outcome(7) != null));
    }

    @Test
    void aSecondTraderDoesNotStart() {
        channel.lockFree = false;
        IllegalStateException error = assertThrows(IllegalStateException.class, intake::start);
        assertTrue(error.getMessage().contains("Another trader is already running"), error.getMessage());
        assertTrue(channel.closed);
        assertFalse(intake.isRunning());
    }

    @Test
    void aMissingSignalsTableStopsTheStartWithAHint() {
        source.failing = new SQLException("ERROR: relation \"public.signals\" does not exist");
        IllegalStateException error = assertThrows(IllegalStateException.class, intake::start);
        assertTrue(error.getMessage().contains("init"), error.getMessage());
        assertTrue(channel.closed);
        assertFalse(intake.isRunning());
    }

    @Test
    void aLostConnectionExitsWithCode3() throws Exception {
        intake.start();
        assertTrue(waitFor(() -> intake.lastCycle() != null));
        channel.alive = false;
        source.failing = new SQLException("An I/O error occurred while sending to the backend.");
        assertTrue(waitFor(() -> exits.equals(List.of(SignalIntake.EXIT_DB_LOST))));
        assertTrue(waitFor(() -> !intake.isActive()));
        Thread.sleep(200);
        assertEquals(List.of(3), exits);  // once only
    }

    @Test
    void aPassingFailureIsTriedAgain() throws Exception {
        intake.start();
        assertTrue(waitFor(() -> intake.lastCycle() != null));
        source.failing = new SQLException("ERROR: canceling statement due to statement timeout");
        int calls = source.pendingCalls;
        assertTrue(waitFor(() -> source.pendingCalls > calls + 1));  // still trying, on the poll interval
        source.failing = null;
        source.add(signal(9, "buy", "today", THURSDAY));
        assertTrue(waitFor(() -> source.outcome(9) != null));
        assertEquals(List.of(), exits);
        assertTrue(intake.isActive());
    }

    @Test
    void stoppingTwiceOrBeforeStartingIsHarmless() {
        intake.stop();
        intake.start();
        intake.stop();
        intake.stop();
        assertFalse(intake.isRunning());
    }

    @Test
    void theLogLineSaysWhatHappened() {
        assertNull(intake.lastCycle());
        assertEquals("signal #7  event #8007  BUY AXISBANK  entry today, session 10 Dec  -> accepted, waiting for the paper broker",
                SignalIntake.describe(signal(7, "buy", "today", THURSDAY), Outcome.accepted()));
        assertEquals("signal #8  event #8008  SELL AXISBANK  entry next_open, session 10 Dec  -> skipped: long only: sells aren't traded yet",
                SignalIntake.describe(signal(8, "sell", "next_open", THURSDAY), Outcome.skipped(SkipReason.LONG_ONLY)));
    }
}
