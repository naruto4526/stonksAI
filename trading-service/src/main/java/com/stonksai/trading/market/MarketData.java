package com.stonksai.trading.market;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

import com.stonksai.trading.kite.TickData;

/**
 * The live feed's data, in memory only: each instrument's latest price, volume and (in full mode)
 * best bid and ask, and its last {@code barsKept} minutes as 1-minute bars. Nothing here is
 * written to the database; a signal's snapshot copies what it needs.
 *
 * <p>Ticks are bucketed by the minute they arrive (quote-mode ticks carry no time stamp).
 */
public final class MarketData {

    /** A price older than this before the moment asked about doesn't count (the feed was down, say). */
    static final Duration MAX_GAP = Duration.ofMinutes(15);

    private final int barsKept;
    private final Map<Long, State> states = new ConcurrentHashMap<>();
    private volatile Instant lastTickAt;

    public MarketData(int barsKept) {
        this.barsKept = barsKept;
    }

    public void onTick(TickData tick, Instant receivedAt) {
        states.computeIfAbsent(tick.token(), State::new).update(tick, receivedAt, barsKept);
        lastTickAt = receivedAt;
    }

    public Optional<LiveQuote> latest(long token) {
        State state = states.get(token);
        return state == null ? Optional.empty() : Optional.of(state.quote());
    }

    /**
     * The price at a moment: the close of the last whole minute that ended at or before it. Empty
     * if that minute isn't in memory (too long ago, before the feed started, or a gap of more
     * than 15 minutes).
     */
    public Optional<BigDecimal> priceAt(long token, Instant at) {
        State state = states.get(token);
        return state == null ? Optional.empty() : state.priceAt(at);
    }

    public List<Bar> bars(long token) {
        State state = states.get(token);
        return state == null ? List.of() : state.bars();
    }

    public int instrumentsWithData() {
        return states.size();
    }

    /** When the last tick of any instrument arrived, or null. */
    public Instant lastTickAt() {
        return lastTickAt;
    }

    /** Forgets everything (at the start of each day's feed). */
    public void clear() {
        states.clear();
        lastTickAt = null;
    }

    private static final class State {
        private final long token;
        private final ArrayDeque<MutableBar> bars = new ArrayDeque<>();
        private double last;
        private long volumeToday;
        private Double bid;
        private Double ask;
        private Long bidQuantity;
        private Long askQuantity;
        private Instant depthAt;
        private Instant updatedAt;

        State(long token) {
            this.token = token;
        }

        synchronized void update(TickData tick, Instant at, int barsKept) {
            long traded = updatedAt == null ? 0 : Math.max(0, tick.volumeToday() - volumeToday);
            last = tick.lastPrice();
            volumeToday = tick.volumeToday();
            updatedAt = at;
            if (tick.full()) {
                bid = tick.bid();
                ask = tick.ask();
                bidQuantity = tick.bidQuantity();
                askQuantity = tick.askQuantity();
                depthAt = at;
            }
            if (last <= 0) {
                return;  // no trade yet today
            }
            Instant minute = at.truncatedTo(ChronoUnit.MINUTES);
            MutableBar current = bars.peekLast();
            if (current == null || current.minute.isBefore(minute)) {
                bars.addLast(new MutableBar(minute, last));
                while (bars.size() > barsKept) {
                    bars.removeFirst();
                }
            } else if (current.minute.isAfter(minute)) {
                return;  // a tick for an earlier minute: the clock moved back; ignore it
            }
            bars.peekLast().add(last, traded);
        }

        synchronized LiveQuote quote() {
            return new LiveQuote(token, BigDecimal.valueOf(last), volumeToday, price(bid), bidQuantity, price(ask),
                    askQuantity, depthAt, updatedAt);
        }

        synchronized Optional<BigDecimal> priceAt(Instant at) {
            Iterator<MutableBar> newestFirst = bars.descendingIterator();
            while (newestFirst.hasNext()) {
                MutableBar bar = newestFirst.next();
                Instant end = bar.minute.plusSeconds(60);
                if (!end.isAfter(at)) {
                    return Duration.between(end, at).compareTo(MAX_GAP) > 0 ? Optional.empty() : Optional.of(BigDecimal.valueOf(bar.close));
                }
            }
            return Optional.empty();
        }

        synchronized List<Bar> bars() {
            List<Bar> copy = new ArrayList<>(bars.size());
            for (MutableBar bar : bars) {
                copy.add(new Bar(bar.minute, bar.open, bar.high, bar.low, bar.close, bar.volume));
            }
            return copy;
        }

        private static BigDecimal price(Double value) {
            return value == null ? null : BigDecimal.valueOf(value);
        }
    }

    private static final class MutableBar {
        final Instant minute;
        final double open;
        double high;
        double low;
        double close;
        long volume;

        MutableBar(Instant minute, double open) {
            this.minute = minute;
            this.open = open;
            this.high = open;
            this.low = open;
            this.close = open;
        }

        void add(double price, long traded) {
            high = Math.max(high, price);
            low = Math.min(low, price);
            close = price;
            volume += traded;
        }
    }
}
