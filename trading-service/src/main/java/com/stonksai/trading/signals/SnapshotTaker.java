package com.stonksai.trading.signals;

import java.math.BigDecimal;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.Locale;
import java.util.Optional;
import java.util.concurrent.Executor;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import com.stonksai.trading.market.LiveMarket;
import com.stonksai.trading.market.LiveQuote;
import com.stonksai.trading.market.MarketData;

/**
 * Takes a snapshot of the market for each signal as it is recorded, whatever its outcome (a
 * skipped sell's direction is still scored later).
 *
 * <p>The stock goes into full mode for its bid and ask (it stays there for the day), and the
 * snapshot waits up to snapshot-wait for them. The price at news time and at decision time come
 * from the minute bars in memory. When the feed isn't live, the snapshot records why.
 */
public final class SnapshotTaker implements SignalIntake.Recorded {

    private static final Logger log = LoggerFactory.getLogger(SnapshotTaker.class);
    private static final Duration POLL = Duration.ofMillis(100);

    private final LiveMarket feed;
    private final MarketData market;
    private final Snapshots snapshots;
    private final Clock clock;
    private final Duration wait;
    private final Executor executor;

    public SnapshotTaker(LiveMarket feed, MarketData market, Snapshots snapshots, Clock clock, Duration wait, Executor executor) {
        this.feed = feed;
        this.market = market;
        this.snapshots = snapshots;
        this.clock = clock;
        this.wait = wait;
        this.executor = executor;
    }

    /** Two daemon threads: snapshots wait for the bid and ask, so they don't hold up the intake. */
    public static ExecutorService defaultExecutor() {
        return Executors.newFixedThreadPool(2, task -> {
            Thread thread = new Thread(task, "snapshot");
            thread.setDaemon(true);
            return thread;
        });
    }

    @Override
    public void recorded(Signal signal, Outcome outcome) {
        executor.execute(() -> {
            try {
                Snapshot snapshot = take(signal);
                if (snapshots.save(snapshot)) {
                    log.info(describe(snapshot));
                }
            } catch (SQLException | RuntimeException e) {
                log.warn("Snapshot for signal #{} failed: {}", signal.decisionId(), e.toString());
            }
        });
    }

    /** Takes the snapshot (blocking up to snapshot-wait). Public for tests. */
    public Snapshot take(Signal signal) {
        Instant now = clock.instant();
        if (!feed.live()) {
            return Snapshot.without(signal, now, feed.state().code(), null, feed.state().description());
        }
        Optional<Long> focused = feed.focus(signal.nseSymbol());
        if (focused.isEmpty()) {
            return Snapshot.without(signal, now, "unknown_symbol", null, "not in Kite's instrument list");
        }
        long token = focused.get();
        Optional<LiveQuote> quote = awaitDepth(token);
        Instant newsTime = parse(signal.newsTime());
        Instant decidedAt = parse(signal.decidedAt());
        Optional<Long> nifty = feed.niftyToken();
        String status = quote.isEmpty() ? "no_price" : quote.get().bid() == null || quote.get().ask() == null ? "no_depth" : "ok";
        LiveQuote q = quote.orElse(null);
        return new Snapshot(signal.decisionId(), clock.instant(), status, signal.nseSymbol(), token,
                q == null ? null : q.lastPrice(), q == null ? null : q.bid(), q == null ? null : q.ask(),
                q == null ? null : q.bidQuantity(), q == null ? null : q.askQuantity(), q == null ? null : q.volumeToday(),
                q == null ? null : q.updatedAt(), priceAt(token, newsTime), priceAt(token, decidedAt),
                nifty.flatMap(market::latest).map(LiveQuote::lastPrice).orElse(null),
                nifty.isEmpty() ? null : priceAt(nifty.get(), newsTime),
                nifty.isEmpty() ? null : priceAt(nifty.get(), decidedAt), null);
    }

    /** The quote once it has a fresh bid and ask, or as it is when the wait runs out. */
    private Optional<LiveQuote> awaitDepth(long token) {
        long deadline = System.nanoTime() + wait.toNanos();
        while (true) {
            Optional<LiveQuote> quote = market.latest(token);
            if (quote.isPresent() && quote.get().depthAt() != null
                    && Duration.between(quote.get().depthAt(), clock.instant()).compareTo(wait) <= 0) {
                return quote;
            }
            if (System.nanoTime() >= deadline) {
                return quote;
            }
            try {
                Thread.sleep(POLL.toMillis());
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return market.latest(token);
            }
        }
    }

    private BigDecimal priceAt(long token, Instant at) {
        return at == null ? null : market.priceAt(token, at).orElse(null);
    }

    /** The decision service's ISO-8601 text times; null if missing or unreadable. */
    static Instant parse(String text) {
        if (text == null || text.isBlank()) {
            return null;
        }
        try {
            return OffsetDateTime.parse(text.strip()).toInstant();
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    static String describe(Snapshot s) {
        if (s.lastPrice() == null) {
            return String.format(Locale.ENGLISH, "snapshot #%d  %s  -> %s%s", s.decisionId(), s.nseSymbol(), s.status(),
                    s.note() == null ? "" : " (" + s.note() + ")");
        }
        return String.format(Locale.ENGLISH, "snapshot #%d  %s  -> %s: last %s, bid %s, ask %s; at news %s, at decision %s; Nifty %s",
                s.decisionId(), s.nseSymbol(), s.status(), s.lastPrice().toPlainString(), plain(s.bid()), plain(s.ask()),
                plain(s.priceAtNews()), plain(s.priceAtDecision()), plain(s.niftyLast()));
    }

    private static String plain(BigDecimal value) {
        return value == null ? "-" : value.toPlainString();
    }
}
