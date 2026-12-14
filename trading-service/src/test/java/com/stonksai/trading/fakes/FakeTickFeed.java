package com.stonksai.trading.fakes;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

import com.stonksai.trading.kite.TickData;
import com.stonksai.trading.kite.TickFeed;

/** A live feed the test drives: connect, disconnect and ticks happen when the test says. */
public final class FakeTickFeed implements TickFeed {

    public record Subscription(List<Long> tokens, Mode mode) {
    }

    public final List<Subscription> subscriptions = new CopyOnWriteArrayList<>();
    public volatile String accessToken;
    public volatile Listener listener;
    public volatile boolean connected;
    public volatile boolean stopped;
    public volatile RuntimeException startFailure;

    @Override
    public void start(String accessToken, Listener listener) {
        if (startFailure != null) {
            throw startFailure;
        }
        this.accessToken = accessToken;
        this.listener = listener;
    }

    /** Kite accepted the connection: the manager subscribes now. */
    public void connect() {
        connected = true;
        listener.connected();
    }

    public void drop() {
        connected = false;
        listener.disconnected();
    }

    public void send(TickData... ticks) {
        listener.ticks(List.of(ticks));
    }

    @Override
    public void subscribe(Collection<Long> tokens, Mode mode) {
        subscriptions.add(new Subscription(new ArrayList<>(tokens), mode));
    }

    @Override
    public void setMode(Collection<Long> tokens, Mode mode) {
        subscriptions.add(new Subscription(new ArrayList<>(tokens), mode));
    }

    @Override
    public boolean connected() {
        return connected && !stopped;
    }

    @Override
    public void stop() {
        stopped = true;
        connected = false;
    }

    public List<Long> tokensIn(Mode mode) {
        List<Long> tokens = new ArrayList<>();
        for (Subscription subscription : subscriptions) {
            if (subscription.mode() == mode) {
                tokens.addAll(subscription.tokens());
            }
        }
        return tokens;
    }
}
