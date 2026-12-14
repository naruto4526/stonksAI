package com.stonksai.trading.kite;

import java.util.Collection;
import java.util.List;

/**
 * Kite's live price stream, one WebSocket connection. {@link KiteTickerFeed} uses the official
 * client's ticker; tests use a fake. Subscriptions are only sent while connected: the listener's
 * {@link Listener#connected()} is the moment to (re)send them, after every reconnect too.
 */
public interface TickFeed {

    enum Mode {
        /** Price, volume, OHLC: 44 bytes a tick. */
        QUOTE,
        /** The same plus five levels of bids and asks: 184 bytes a tick, and many more ticks. */
        FULL
    }

    interface Listener {
        void connected();

        void disconnected();

        void ticks(List<TickData> ticks);

        void error(String message);
    }

    /** Connects with the day's access token; reconnects by itself until {@link #stop()}. */
    void start(String accessToken, Listener listener);

    void subscribe(Collection<Long> tokens, Mode mode);

    void setMode(Collection<Long> tokens, Mode mode);

    boolean connected();

    /** Disconnects for good. Never throws. */
    void stop();
}
