package com.stonksai.trading.config;

import java.time.Clock;

import javax.sql.DataSource;

import org.springframework.boot.SpringApplication;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

import com.stonksai.trading.db.ControlChannel;
import com.stonksai.trading.db.PgControlChannel;
import com.stonksai.trading.kite.KiteApi;
import com.stonksai.trading.kite.KiteTickerFeed;
import com.stonksai.trading.kite.OfficialKiteApi;
import com.stonksai.trading.market.FeedManager;
import com.stonksai.trading.market.JdbcReferenceData;
import com.stonksai.trading.market.KiteHealthIndicator;
import com.stonksai.trading.market.KitePriceFeed;
import com.stonksai.trading.market.Market;
import com.stonksai.trading.market.MarketData;
import com.stonksai.trading.market.PriceFeed;
import com.stonksai.trading.market.ReferenceData;
import com.stonksai.trading.session.JdbcKiteSessions;
import com.stonksai.trading.session.KiteSessionService;
import com.stonksai.trading.session.KiteSessions;
import com.stonksai.trading.signals.IntakeHealthIndicator;
import com.stonksai.trading.signals.IntakeRules;
import com.stonksai.trading.signals.JdbcSnapshots;
import com.stonksai.trading.signals.SignalIntake;
import com.stonksai.trading.signals.SignalStore;
import com.stonksai.trading.signals.SnapshotTaker;
import com.stonksai.trading.signals.Snapshots;

/** Puts the pieces together. The connection pool and Flyway come from Spring Boot's own configuration. */
@Configuration(proxyBeanMethods = false)
public class TradingConfiguration {

    @Bean
    public Clock clock() {
        return Clock.system(Market.ZONE);
    }

    @Bean
    public IntakeRules intakeRules() {
        return new IntakeRules();
    }

    @Bean
    public SignalStore signalStore(DataSource dataSource, TradingProperties properties) {
        return new SignalStore(dataSource, properties.decisionSchema());
    }

    /** The control channel uses the pool's address and login, on a connection of its own. */
    @Bean
    public ControlChannel.Opener controlChannelOpener(Environment environment) {
        String url = environment.getRequiredProperty("spring.datasource.url");
        String username = environment.getProperty("spring.datasource.username");
        String password = environment.getProperty("spring.datasource.password");
        return () -> PgControlChannel.connect(url, username, password);
    }

    // Kite: the API, the day's login, the reference data and the live feed

    @Bean
    public KiteApi kiteApi(TradingProperties properties) {
        TradingProperties.Kite kite = properties.kite();
        return kite.configured() ? new OfficialKiteApi(kite.apiKey(), kite.apiSecret()) : KiteApi.unconfigured();
    }

    @Bean
    public KiteSessions kiteSessions(DataSource dataSource) {
        return new JdbcKiteSessions(dataSource);
    }

    @Bean
    public KiteSessionService kiteSessionService(KiteApi api, KiteSessions sessions, Clock clock, TradingProperties properties) {
        return new KiteSessionService(api, sessions, clock, properties.kite().tokenFlushAt(), properties.kite().configured());
    }

    @Bean
    public ReferenceData referenceData(DataSource dataSource, TradingProperties properties) {
        return new JdbcReferenceData(dataSource, properties.decisionSchema());
    }

    @Bean
    public MarketData marketData(TradingProperties properties) {
        return new MarketData(properties.kite().barsKept());
    }

    @Bean
    public FeedManager feedManager(KiteSessionService sessions, KiteApi api, ReferenceData reference, MarketData market,
                                   Clock clock, TradingProperties properties) {
        TradingProperties.Kite kite = properties.kite();
        return new FeedManager(sessions, api, reference, () -> new KiteTickerFeed(kite.apiKey()), market, clock, kite);
    }

    /** Named so that it shows as "kite" in /actuator/health. */
    @Bean
    public KiteHealthIndicator kiteHealthIndicator(FeedManager feeds, Clock clock) {
        return new KiteHealthIndicator(feeds, clock);
    }

    @Bean
    public PriceFeed priceFeed(FeedManager feeds, MarketData market) {
        return new KitePriceFeed(feeds, market);
    }

    // Signals: intake, and a snapshot of the market for each

    @Bean
    public Snapshots snapshots(DataSource dataSource) {
        return new JdbcSnapshots(dataSource);
    }

    @Bean
    public SnapshotTaker snapshotTaker(FeedManager feeds, MarketData market, Snapshots snapshots, Clock clock,
                                       TradingProperties properties) {
        return new SnapshotTaker(feeds, market, snapshots, clock, properties.kite().snapshotWait(), SnapshotTaker.defaultExecutor());
    }

    @Bean
    public SignalIntake signalIntake(ControlChannel.Opener opener, SignalStore store, IntakeRules rules, Clock clock,
                                     TradingProperties properties, ApplicationContext context, SnapshotTaker snapshotTaker) {
        return new SignalIntake(opener, store, rules, clock, properties.intake(), code -> exitLater(context, code), snapshotTaker);
    }

    /** Named so that it shows as "intake" in /actuator/health. */
    @Bean
    public IntakeHealthIndicator intakeHealthIndicator(SignalIntake intake, Clock clock, TradingProperties properties) {
        return new IntakeHealthIndicator(intake, clock, properties.intake().healthyWithin());
    }

    /** Exits from a thread of its own: the caller may be a thread the shutdown waits for. */
    private static void exitLater(ApplicationContext context, int code) {
        Thread thread = new Thread(() -> System.exit(SpringApplication.exit(context, () -> code)), "exit");
        thread.start();
    }
}
