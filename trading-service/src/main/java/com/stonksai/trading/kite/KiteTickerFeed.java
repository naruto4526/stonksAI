package com.stonksai.trading.kite;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;

import com.zerodhatech.kiteconnect.kitehttp.exceptions.KiteException;
import com.zerodhatech.models.Depth;
import com.zerodhatech.models.Tick;
import com.zerodhatech.ticker.KiteTicker;
import com.zerodhatech.ticker.OnConnect;
import com.zerodhatech.ticker.OnDisconnect;
import com.zerodhatech.ticker.OnError;
import com.zerodhatech.ticker.OnTicks;

/** The live feed through the official client's KiteTicker. */
public final class KiteTickerFeed implements TickFeed {

    /**
     * The client's own reconnection: it must be a positive count (-1, "for ever" in old versions, is
     * refused). 1,000 tries at most 30 seconds apart outlast a whole session even if the count never
     * resets; the feed is stopped after the close and started afresh each day anyway.
     */
    static final int RETRIES = 1000;
    static final int RETRY_INTERVAL_SECONDS = 30;

    private final String apiKey;
    private volatile KiteTicker ticker;
    private volatile Listener listener;

    public KiteTickerFeed(String apiKey) {
        this.apiKey = apiKey;
    }

    @Override
    public synchronized void start(String accessToken, Listener listener) {
        KiteTicker created = new KiteTicker(accessToken, apiKey);
        created.setOnConnectedListener(new OnConnect() {
            @Override
            public void onConnected() {
                listener.connected();
            }
        });
        created.setOnDisconnectedListener(new OnDisconnect() {
            @Override
            public void onDisconnected() {
                listener.disconnected();
            }
        });
        created.setOnErrorListener(new OnError() {
            @Override
            public void onError(Exception exception) {
                listener.error(String.valueOf(exception.getMessage()));
            }

            @Override
            public void onError(KiteException kiteException) {
                listener.error(String.valueOf(kiteException.getMessage()));
            }

            @Override
            public void onError(String error) {
                listener.error(error);
            }
        });
        created.setOnTickerArrivalListener(new OnTicks() {
            @Override
            public void onTicks(ArrayList<Tick> ticks) {
                List<TickData> converted = new ArrayList<>(ticks.size());
                for (Tick tick : ticks) {
                    converted.add(convert(tick));
                }
                listener.ticks(converted);
            }
        });
        List<String> refused = configureReconnection(created);
        if (!refused.isEmpty()) {
            listener.error("Reconnection settings refused: " + String.join("; ", refused));
        }
        this.listener = listener;
        ticker = created;
        try {
            created.connect();
        } catch (RuntimeException e) {
            throw e;
        } catch (Exception e) {  // older client versions declared WebSocketException and IOException here
            throw new IllegalStateException("Connecting to Kite's live feed failed: " + e.getMessage(), e);
        }
    }

    @Override
    public void subscribe(Collection<Long> tokens, Mode mode) {
        KiteTicker current = ticker;
        if (current == null || tokens.isEmpty()) {
            return;
        }
        ArrayList<Long> list = new ArrayList<>(tokens);
        try {
            current.subscribe(list);
            current.setMode(list, mode(mode));
        } catch (Exception e) {  // runs on the feed's own thread: report, don't throw
            report("Subscribing " + list.size() + " instruments failed: " + e.getMessage());
        }
    }

    @Override
    public void setMode(Collection<Long> tokens, Mode mode) {
        KiteTicker current = ticker;
        if (current != null && !tokens.isEmpty()) {
            try {
                current.setMode(new ArrayList<>(tokens), mode(mode));
            } catch (Exception e) {
                report("Changing the mode failed: " + e.getMessage());
            }
        }
    }

    private void report(String message) {
        Listener current = listener;
        if (current != null) {
            current.error(message);
        }
    }

    @Override
    public boolean connected() {
        KiteTicker current = ticker;
        return current != null && current.isConnectionOpen();
    }

    @Override
    public synchronized void stop() {
        KiteTicker current = ticker;
        ticker = null;
        if (current != null) {
            try {
                current.setTryReconnection(false);
                current.disconnect();
            } catch (Exception ignored) {
                // already closed
            }
        }
    }

    /**
     * Turns on the client's reconnection, setting each value on its own so that one refused value
     * doesn't leave the other at the client's default. Returns what was refused; empty when all is set.
     */
    static List<String> configureReconnection(KiteTicker ticker) {
        List<String> refused = new ArrayList<>();
        ticker.setTryReconnection(true);
        try {
            ticker.setMaximumRetries(RETRIES);
        } catch (Error e) {
            throw e;
        } catch (Throwable e) {  // KiteException extends Throwable: only for out-of-range values
            refused.add("maximum retries " + RETRIES + ": " + e.getMessage());
        }
        try {
            ticker.setMaximumRetryInterval(RETRY_INTERVAL_SECONDS);
        } catch (Error e) {
            throw e;
        } catch (Throwable e) {
            refused.add("retry interval " + RETRY_INTERVAL_SECONDS + " s: " + e.getMessage());
        }
        return refused;
    }

    private static String mode(Mode mode) {
        return mode == Mode.FULL ? KiteTicker.modeFull : KiteTicker.modeQuote;
    }

    static TickData convert(Tick tick) {
        Double bid = null;
        Double ask = null;
        Long bidQuantity = null;
        Long askQuantity = null;
        Map<String, ArrayList<Depth>> depth = tick.getMarketDepth();
        boolean full = depth != null && !depth.isEmpty();
        if (full) {
            Depth bestBid = best(depth.get("buy"));
            Depth bestAsk = best(depth.get("sell"));
            if (bestBid != null) {
                bid = bestBid.getPrice();
                bidQuantity = (long) bestBid.getQuantity();
            }
            if (bestAsk != null) {
                ask = bestAsk.getPrice();
                askQuantity = (long) bestAsk.getQuantity();
            }
        }
        return new TickData(tick.getInstrumentToken(), tick.getLastTradedPrice(), tick.getVolumeTradedToday(), bid,
                bidQuantity, ask, askQuantity, full, tick.getTickTimestamp() == null ? null : tick.getTickTimestamp().toInstant());
    }

    /** The first level, if it has a price (an empty side comes as zeros). */
    private static Depth best(List<Depth> side) {
        if (side == null || side.isEmpty() || side.get(0) == null || side.get(0).getPrice() <= 0) {
            return null;
        }
        return side.get(0);
    }
}
