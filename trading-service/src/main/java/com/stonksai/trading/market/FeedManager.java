package com.stonksai.trading.market;

import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.SmartLifecycle;

import com.stonksai.trading.config.TradingProperties;
import com.stonksai.trading.kite.KiteApi;
import com.stonksai.trading.kite.KiteCallException;
import com.stonksai.trading.kite.TickData;
import com.stonksai.trading.kite.TickFeed;
import com.stonksai.trading.session.KiteSession;
import com.stonksai.trading.session.KiteSessionService;

/**
 * Runs the live feed when it should run: on a trading day, between feed-from and feed-until,
 * with a valid login. Checked every 15 seconds, and straight after a login.
 *
 * <ul>
 *   <li>Each day it reads the universe and holidays (the decision service's tables), downloads
 *       Kite's instrument list, and subscribes to the universe and the Nifty in quote mode.</li>
 *   <li>{@link #focus(String)} puts a stock in full mode, for its bid and ask, for the rest of the
 *       day (a signal does this).</li>
 *   <li>After a reconnect the subscriptions are sent again.</li>
 *   <li>If Kite rejects the token, the login is ended and the reminders start.</li>
 *   <li>On a trading day without a login, the log reminds you every 15 minutes from
 *       login-reminder-from until the close.</li>
 * </ul>
 */
public class FeedManager implements SmartLifecycle, LiveMarket {

    static final Duration CHECK_EVERY = Duration.ofSeconds(15);
    static final Duration REMIND_EVERY = Duration.ofMinutes(15);
    static final String LOGIN_URL = "http://127.0.0.1:8080/kite/login";

    private static final Logger log = LoggerFactory.getLogger(FeedManager.class);

    private final KiteSessionService sessions;
    private final KiteApi api;
    private final ReferenceData reference;
    private final Supplier<TickFeed> feeds;
    private final MarketData market;
    private final Clock clock;
    private final TradingProperties.Kite settings;

    private final Object lock = new Object();
    private final Set<Long> fullTokens = ConcurrentHashMap.newKeySet();
    private volatile TradingCalendar calendar = TradingCalendar.weekendsOnly();
    private volatile List<UniverseStock> universe = List.of();
    private volatile LocalDate referenceDay;
    private volatile InstrumentMap instruments;
    private volatile TickFeed feed;
    private volatile long feedSessionId = -1;
    private volatile FeedState state = FeedState.NO_SESSION;
    private volatile String lastError;
    private volatile Instant nextReminderAt;
    private volatile boolean running;
    private ScheduledExecutorService scheduler;

    public FeedManager(KiteSessionService sessions, KiteApi api, ReferenceData reference, Supplier<TickFeed> feeds,
                       MarketData market, Clock clock, TradingProperties.Kite settings) {
        this.sessions = sessions;
        this.api = api;
        this.reference = reference;
        this.feeds = feeds;
        this.market = market;
        this.clock = clock;
        this.settings = settings;
    }

    @Override
    public void start() {
        synchronized (lock) {
            if (running) {
                return;
            }
            scheduler = Executors.newSingleThreadScheduledExecutor(task -> {
                Thread thread = new Thread(task, "kite-feed");
                thread.setDaemon(true);
                return thread;
            });
            sessions.onNewSession(session -> {
                ScheduledExecutorService current = scheduler;
                if (current != null) {
                    current.execute(this::checkSafely);
                }
            });
            scheduler.scheduleWithFixedDelay(this::checkSafely, 0, CHECK_EVERY.toSeconds(), TimeUnit.SECONDS);
            running = true;
        }
        log.info(settings.configured() ? "Kite: log in each trading day after 07:35 at {}" : "Kite: {}",
                settings.configured() ? LOGIN_URL : FeedState.NOT_CONFIGURED.description());
    }

    @Override
    public void stop() {
        ScheduledExecutorService current;
        synchronized (lock) {
            if (!running) {
                return;
            }
            running = false;
            current = scheduler;
            scheduler = null;
        }
        current.shutdownNow();
        stopFeed("shutting down");
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    private void checkSafely() {
        try {
            check();
        } catch (RuntimeException e) {
            lastError = e.getMessage();
            log.error("Live feed check failed", e);
        }
    }

    /** One look at the clock and the login: start, keep or stop the feed. Public for tests. */
    public void check() {
        synchronized (lock) {
            if (!settings.configured()) {
                state = FeedState.NOT_CONFIGURED;
                return;
            }
            Instant now = clock.instant();
            ZonedDateTime local = now.atZone(Market.ZONE);
            LocalDate today = local.toLocalDate();
            LocalTime time = local.toLocalTime();
            readReference(today);
            boolean tradingDay = calendar.isTradingDay(today);
            Optional<KiteSession> session = sessions.current();
            if (session.isEmpty()) {
                stopFeed("no Kite login");
                state = FeedState.NO_SESSION;
                remindIfDue(now, tradingDay, time);
                return;
            }
            nextReminderAt = null;
            if (!tradingDay || time.isBefore(settings.feedFrom()) || !time.isBefore(settings.feedUntil())) {
                stopFeed("outside market hours");
                state = !tradingDay ? FeedState.NOT_TRADING_DAY
                        : time.isBefore(settings.feedFrom()) ? FeedState.BEFORE_HOURS : FeedState.AFTER_HOURS;
                return;
            }
            KiteSession current = session.get();
            if (feed != null && feedSessionId != current.id()) {
                stopFeed("a new login");
            }
            if (instruments == null || !today.equals(instruments.day())) {
                if (!loadInstruments(current, today)) {
                    return;
                }
            }
            if (feed == null) {
                startFeed(current);
            }
        }
    }

    /** Universe and holidays, once a day (they change when the decision service's init runs). */
    private void readReference(LocalDate today) {
        if (today.equals(referenceDay)) {
            return;
        }
        try {
            universe = reference.universe();
            calendar = new TradingCalendar(reference.holidays());
            referenceDay = today;
            log.info("Reference data: {} stocks in the universe, {} holidays", universe.size(), calendar.size());
            if (!calendar.covers(today.getYear())) {
                log.warn("No NSE holidays are listed for {}: holidays will look like trading days. Add them to "
                        + "decision-service/data/securities/nse_holidays.txt and restart.", today.getYear());
            }
            if (universe.isEmpty()) {
                log.warn("The universe table is empty: only the Nifty will be in the feed. Run the decision service's init.");
            }
        } catch (SQLException e) {
            lastError = "reading the universe and holidays: " + e.getMessage();
            log.warn("Couldn't read the universe and holidays (is the decision service's init up to date?): {}", e.getMessage());
        }
    }

    private boolean loadInstruments(KiteSession session, LocalDate today) {
        state = FeedState.STARTING;
        try {
            InstrumentMap map = InstrumentMap.build(api.instruments(session.accessToken(), "NSE"), universe, today);
            if (instruments != null && !today.equals(instruments.day())) {
                market.clear();
                fullTokens.clear();
            }
            instruments = map;
            log.info("Instruments for {}: {} NSE stocks; {} of {} universe stocks found{}; NIFTY 50 {}", today,
                    map.stocksListed(), map.universeFound(), universe.size(),
                    map.missing().isEmpty() ? "" : ", not found: " + String.join(", ", map.missing()),
                    map.niftyToken().map(t -> "found").orElse("not found"));
            return true;
        } catch (KiteCallException e) {
            lastError = e.getMessage();
            if (e.tokenRejected()) {
                sessions.invalidate(session, "Kite rejected the access token");
                state = FeedState.NO_SESSION;
            } else {
                state = FeedState.ERROR;
                log.warn("Couldn't download Kite's instrument list; trying again shortly: {}", e.getMessage());
            }
            return false;
        }
    }

    private void startFeed(KiteSession session) {
        TickFeed created = feeds.get();
        feed = created;
        feedSessionId = session.id();
        state = FeedState.STARTING;
        try {
            created.start(session.accessToken(), new Listener(created));
        } catch (RuntimeException e) {
            lastError = e.getMessage();
            state = FeedState.ERROR;
            log.warn("Couldn't connect to Kite's live feed; trying again shortly: {}", e.getMessage());
            feed = null;
            created.stop();
        }
    }

    private void stopFeed(String reason) {
        TickFeed current = feed;
        if (current != null) {
            feed = null;
            feedSessionId = -1;
            current.stop();
            log.info("Live prices stopped: {}", reason);
        }
    }

    private void remindIfDue(Instant now, boolean tradingDay, LocalTime time) {
        if (!tradingDay || time.isBefore(settings.loginReminderFrom()) || !time.isBefore(Market.CLOSE)) {
            return;
        }
        if (nextReminderAt == null || !now.isBefore(nextReminderAt)) {
            log.warn("No Kite login today: log in at {} (after 07:35). Until then, signals are recorded without prices.",
                    LOGIN_URL);
            nextReminderAt = now.plus(REMIND_EVERY);
        }
    }

    /**
     * Puts a stock in full mode (bid and ask) for the rest of the day, subscribing it first if it
     * isn't in the universe. Returns its token, or empty if Kite's list doesn't have it or the
     * instruments aren't loaded yet.
     */
    @Override
    public Optional<Long> focus(String nseSymbol) {
        InstrumentMap map = instruments;
        if (map == null) {
            return Optional.empty();
        }
        Optional<Long> token = map.token(nseSymbol);
        token.ifPresent(t -> {
            if (fullTokens.add(t)) {
                TickFeed current = feed;
                if (current != null && current.connected()) {
                    current.subscribe(List.of(t), TickFeed.Mode.FULL);
                }
            }
        });
        return token;
    }

    /** A stock's token in today's instrument list, without changing its mode. */
    public Optional<Long> token(String nseSymbol) {
        InstrumentMap map = instruments;
        return map == null ? Optional.empty() : map.token(nseSymbol);
    }

    /** Whether ticks are flowing (connected now). */
    @Override
    public boolean live() {
        TickFeed current = feed;
        return current != null && current.connected() && state == FeedState.CONNECTED;
    }

    @Override
    public FeedState state() {
        return state;
    }

    @Override
    public Optional<Long> niftyToken() {
        InstrumentMap map = instruments;
        return map == null ? Optional.empty() : map.niftyToken();
    }

    public FeedStatus status() {
        Optional<KiteSession> session = sessions.current();
        InstrumentMap map = instruments;
        List<String> full = new ArrayList<>();
        if (map != null) {
            for (Long token : fullTokens) {
                full.add(map.symbol(token).orElse(String.valueOf(token)));
            }
        }
        return new FeedStatus(state, session.map(KiteSession::userId).orElse(null),
                session.map(KiteSession::validUntil).orElse(null), map == null ? null : map.day(),
                map == null ? 0 : map.feedTokens().size(), map == null ? List.of() : map.missing(), full,
                market.instrumentsWithData(), market.lastTickAt(), lastError, calendar.size());
    }

    /** Receives the feed's events; ignores those of a feed that has since been replaced. */
    private final class Listener implements TickFeed.Listener {
        private final TickFeed owner;

        Listener(TickFeed owner) {
            this.owner = owner;
        }

        private boolean stale() {
            return feed != owner;
        }

        @Override
        public void connected() {
            if (stale()) {
                return;
            }
            InstrumentMap map = instruments;
            List<Long> quote = map == null ? List.of() : map.feedTokens();
            owner.subscribe(quote, TickFeed.Mode.QUOTE);
            if (!fullTokens.isEmpty()) {
                owner.subscribe(new ArrayList<>(fullTokens), TickFeed.Mode.FULL);
            }
            state = FeedState.CONNECTED;
            log.info("Live prices: connected; {} instruments in quote mode, {} in full mode", quote.size(), fullTokens.size());
        }

        @Override
        public void disconnected() {
            if (!stale()) {
                state = FeedState.DISCONNECTED;
                log.warn("Live prices: disconnected; reconnecting");
            }
        }

        @Override
        public void ticks(List<TickData> ticks) {
            if (stale()) {
                return;
            }
            Instant at = clock.instant();
            for (TickData tick : ticks) {
                market.onTick(tick, at);
            }
        }

        @Override
        public void error(String message) {
            if (!stale()) {
                lastError = message;
                log.warn("Live prices: {}", message);
            }
        }
    }
}
