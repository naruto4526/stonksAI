package com.stonksai.trading.signals;

import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.IntConsumer;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.SmartLifecycle;

import com.stonksai.trading.config.TradingProperties;
import com.stonksai.trading.db.ControlChannel;

/**
 * Picks up new signals and records an outcome for each, on a thread of its own.
 *
 * <p>At start it opens the control channel, takes the "trader" lock (so only one instance ever
 * runs) and listens on stonks_signals. Then it loops: read every signal without an outcome,
 * classify it, record the outcome, and wait for a NOTIFY or the poll interval, whichever comes
 * first. The periodic check is the backstop for a NOTIFY sent while the service was down or
 * between two reads; a signal is never handled twice, because its outcome's key is the decision id.
 *
 * <p>If the control channel breaks (PostgreSQL restarted, say), the lock is gone with it: the
 * service exits with code 3, like the decision service, and Docker starts a fresh one.
 */
public final class SignalIntake implements SmartLifecycle {

    public static final String CHANNEL = "stonks_signals";
    public static final String LOCK_NAME = "trader";
    public static final int EXIT_DB_LOST = 3;

    private static final Logger log = LoggerFactory.getLogger(SignalIntake.class);
    private static final DateTimeFormatter SESSION = DateTimeFormatter.ofPattern("d MMM", Locale.ENGLISH);

    private final ControlChannel.Opener opener;
    private final SignalSource source;
    private final IntakeRules rules;
    private final Clock clock;
    private final TradingProperties.Intake settings;
    private final IntConsumer exit;
    private final Recorded recordedListener;

    /** Told about each outcome right after it is recorded (the snapshot is taken from here). */
    @FunctionalInterface
    public interface Recorded {
        void recorded(Signal signal, Outcome outcome);
    }

    private final Object lifecycle = new Object();
    private final AtomicLong recorded = new AtomicLong();
    private volatile boolean started;
    private volatile boolean active;
    private volatile Instant lastCycle;
    private ControlChannel channel;
    private Thread worker;

    /** @param exit called with an exit code when the service must stop (the database connection is lost) */
    public SignalIntake(ControlChannel.Opener opener, SignalSource source, IntakeRules rules, Clock clock,
                        TradingProperties.Intake settings, IntConsumer exit) {
        this(opener, source, rules, clock, settings, exit, (signal, outcome) -> { });
    }

    /** @param recordedListener told about each outcome once it is recorded; must not block for long */
    public SignalIntake(ControlChannel.Opener opener, SignalSource source, IntakeRules rules, Clock clock,
                        TradingProperties.Intake settings, IntConsumer exit, Recorded recordedListener) {
        this.opener = opener;
        this.source = source;
        this.rules = rules;
        this.clock = clock;
        this.settings = settings;
        this.exit = exit;
        this.recordedListener = recordedListener;
    }

    @Override
    public void start() {
        int waiting;
        synchronized (lifecycle) {
            if (started) {
                return;
            }
            ControlChannel opened = null;
            try {
                opened = opener.open();
                if (!opened.tryLock(LOCK_NAME)) {
                    throw new IllegalStateException("Another trader is already running: it holds the database lock '"
                            + LOCK_NAME + "'. Stop it first.");
                }
                opened.listen(CHANNEL);
                waiting = source.pending(settings.batchSize()).size();  // also shows the signals table is there
            } catch (SQLException e) {
                closeQuietly(opened);
                throw new IllegalStateException("The signal intake couldn't start: " + e.getMessage()
                        + " (the signals table is created by the decision service's init)", e);
            } catch (RuntimeException e) {
                closeQuietly(opened);
                throw e;
            }
            channel = opened;
            active = true;
            started = true;
            worker = new Thread(this::run, "signal-intake");
            worker.setDaemon(true);
            worker.start();
        }
        log.info("Signal intake started: holding the '{}' lock, listening on {}, checking every {} s; {}{} signal(s) waiting",
                LOCK_NAME, CHANNEL, settings.pollInterval().toSeconds(), waiting, waiting >= settings.batchSize() ? "+" : "");
    }

    @Override
    public void stop() {
        Thread thread;
        ControlChannel closing;
        synchronized (lifecycle) {
            if (!started) {
                return;
            }
            started = false;
            active = false;
            thread = worker;
            closing = channel;
            worker = null;
            channel = null;
        }
        if (thread != null && thread != Thread.currentThread()) {
            thread.interrupt();
            try {
                thread.join(settings.pollInterval().plusSeconds(5).toMillis());
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        closeQuietly(closing);  // releases the lock
        log.info("Signal intake stopped; {} signal(s) recorded since it started", recorded.get());
    }

    @Override
    public boolean isRunning() {
        return started;
    }

    /** Whether the loop is still going (false once stopped, or after the database was lost). */
    public boolean isActive() {
        return active;
    }

    /** When the last full read finished, or null before the first. */
    public Instant lastCycle() {
        return lastCycle;
    }

    public long recordedCount() {
        return recorded.get();
    }

    /**
     * Reads every signal without an outcome and records one for each. Returns how many it
     * recorded. Normally called by the loop; public for tests.
     */
    public int intakeOnce() throws SQLException {
        int count = 0;
        while (true) {
            List<Signal> batch = source.pending(settings.batchSize());
            Instant now = clock.instant();
            int progress = 0;
            for (Signal signal : batch) {
                Outcome outcome = rules.classify(signal, now);
                if (source.record(signal.decisionId(), outcome)) {
                    progress++;
                    recorded.incrementAndGet();
                    log.info(describe(signal, outcome));
                    try {
                        recordedListener.recorded(signal, outcome);
                    } catch (RuntimeException e) {
                        log.warn("After recording signal #{}: {}", signal.decisionId(), e.toString());
                    }
                }
            }
            count += progress;
            if (batch.size() < settings.batchSize() || progress == 0) {
                return count;
            }
        }
    }

    static String describe(Signal signal, Outcome outcome) {
        return String.format(Locale.ENGLISH, "signal #%d  event #%d  %s %s  entry %s, session %s  -> %s",
                signal.decisionId(), signal.eventId(), signal.action().toUpperCase(Locale.ENGLISH),
                signal.nseSymbol() == null ? "?" : signal.nseSymbol(), signal.entry(),
                SESSION.format(signal.sessionDate()), outcome.describe());
    }

    private void run() {
        while (active) {
            try {
                intakeOnce();
                lastCycle = clock.instant();
                if (!active) {
                    break;
                }
                channel().await(settings.pollInterval());
            } catch (SQLException e) {
                if (!active) {
                    break;
                }
                ControlChannel current = channel();
                if (current == null || !current.alive()) {
                    log.error("Lost the database connection ({}). Exiting with code {} so that Docker starts a fresh trader.",
                            e.getMessage(), EXIT_DB_LOST);
                    active = false;
                    exit.accept(EXIT_DB_LOST);
                    return;
                }
                log.warn("Signal intake failed, trying again in {} s: {}", settings.pollInterval().toSeconds(), e.getMessage());
                pause(settings.pollInterval());
            } catch (RuntimeException e) {
                if (!active) {
                    break;
                }
                log.error("Signal intake failed unexpectedly; trying again", e);
                pause(settings.pollInterval());
            }
        }
    }

    private ControlChannel channel() {
        synchronized (lifecycle) {
            return channel;
        }
    }

    private static void pause(Duration duration) {
        try {
            Thread.sleep(duration.toMillis());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private static void closeQuietly(ControlChannel channel) {
        if (channel != null) {
            channel.close();
        }
    }
}
