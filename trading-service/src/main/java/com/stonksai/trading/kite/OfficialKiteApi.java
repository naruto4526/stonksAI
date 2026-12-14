package com.stonksai.trading.kite;

import java.util.ArrayList;
import java.util.List;

import com.zerodhatech.kiteconnect.KiteConnect;
import com.zerodhatech.models.Instrument;
import com.zerodhatech.models.User;

/**
 * Kite Connect through Zerodha's official Java client. The only class, with
 * {@link KiteTickerFeed}, that touches the client, so the rest is tested without it.
 */
public final class OfficialKiteApi implements KiteApi {

    private final String apiKey;
    private final String apiSecret;
    private final KiteConnect kite;

    public OfficialKiteApi(String apiKey, String apiSecret) {
        this.apiKey = apiKey;
        this.apiSecret = apiSecret;
        this.kite = new KiteConnect(apiKey);
    }

    @Override
    public String loginUrl() {
        return kite.getLoginURL();
    }

    @Override
    public synchronized KiteLogin createSession(String requestToken) throws KiteCallException {
        try {
            User user = kite.generateSession(requestToken, apiSecret);
            if (user == null || user.accessToken == null) {
                throw new KiteCallException("Kite returned no access token", false);
            }
            return new KiteLogin(user.userId, user.accessToken);
        } catch (KiteCallException e) {
            throw e;
        } catch (Error e) {
            throw e;
        } catch (Throwable e) {  // the client's KiteException isn't an Exception subclass in every version
            throw failure("Logging in", e);
        }
    }

    @Override
    public synchronized List<KiteInstrument> instruments(String accessToken, String exchange) throws KiteCallException {
        try {
            KiteConnect session = new KiteConnect(apiKey);
            session.setAccessToken(accessToken);
            List<KiteInstrument> rows = new ArrayList<>();
            for (Instrument i : session.getInstruments(exchange)) {
                rows.add(new KiteInstrument(i.instrument_token, i.exchange, i.tradingsymbol, i.name, i.segment,
                        i.instrument_type));
            }
            return rows;
        } catch (Error e) {
            throw e;
        } catch (Throwable e) {
            throw failure("Downloading the " + exchange + " instrument list", e);
        }
    }

    /** Kite's TokenException (and its 403 replies) mean the token is no good: log in again. */
    static KiteCallException failure(String what, Throwable e) {
        String type = e.getClass().getSimpleName();
        String message = e.getMessage() == null ? type : e.getMessage();
        boolean tokenRejected = type.equals("TokenException") || message.contains("Incorrect `api_key` or `access_token`")
                || message.contains("Token is invalid or has expired");
        return new KiteCallException(what + " failed: " + message, tokenRejected, e);
    }
}
