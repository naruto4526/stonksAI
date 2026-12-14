package com.stonksai.trading.market;

import java.util.Optional;

/** {@link PriceFeed} over the live feed: the latest quote of a stock in the feed. */
public final class KitePriceFeed implements PriceFeed {

    private final FeedManager feeds;
    private final MarketData market;

    public KitePriceFeed(FeedManager feeds, MarketData market) {
        this.feeds = feeds;
        this.market = market;
    }

    @Override
    public Optional<Quote> latest(String nseSymbol) {
        return feeds.token(nseSymbol).flatMap(market::latest)
                .map(q -> new Quote(nseSymbol, q.lastPrice(), q.bid(), q.ask(), q.volumeToday(), q.updatedAt()));
    }
}
