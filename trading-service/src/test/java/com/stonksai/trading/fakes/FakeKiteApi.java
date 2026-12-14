package com.stonksai.trading.fakes;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

import com.stonksai.trading.kite.KiteApi;
import com.stonksai.trading.kite.KiteCallException;
import com.stonksai.trading.kite.KiteInstrument;
import com.stonksai.trading.kite.KiteLogin;

/** Kite without the network: logins and instrument lists set by the test. */
public final class FakeKiteApi implements KiteApi {

    public final List<String> requestTokens = new CopyOnWriteArrayList<>();
    public final List<String> instrumentCalls = new CopyOnWriteArrayList<>();
    public volatile List<KiteInstrument> instruments = new ArrayList<>(standardInstruments());
    public volatile KiteCallException loginFailure;
    public volatile KiteCallException instrumentsFailure;
    public volatile String userId = "AB1234";
    private int logins;

    /** AXISBANK, TCS, ZUARIGLOB (BE series), NIFTY 50, plus things to ignore. */
    public static List<KiteInstrument> standardInstruments() {
        return List.of(
                new KiteInstrument(1510401, "NSE", "AXISBANK", "AXIS BANK", "NSE", "EQ"),
                new KiteInstrument(2953217, "NSE", "TCS", "TATA CONSULTANCY SERV LT", "NSE", "EQ"),
                new KiteInstrument(1446657, "NSE", "ZUARIGLOB-BE", "ZUARI GLOBAL", "NSE", "EQ"),
                new KiteInstrument(256265, "NSE", "NIFTY 50", "NIFTY 50", "INDICES", "EQ"),
                new KiteInstrument(260105, "NSE", "NIFTY BANK", "NIFTY BANK", "INDICES", "EQ"),
                new KiteInstrument(128083204, "BSE", "AXISBANK", "AXIS BANK", "BSE", "EQ"),
                new KiteInstrument(12345678, "NFO", "AXISBANK26DECFUT", "AXISBANK", "NFO-FUT", "FUT"));
    }

    @Override
    public String loginUrl() {
        return "https://kite.zerodha.com/connect/login?v=3&api_key=test";
    }

    @Override
    public synchronized KiteLogin createSession(String requestToken) throws KiteCallException {
        requestTokens.add(requestToken);
        if (loginFailure != null) {
            throw loginFailure;
        }
        logins++;
        return new KiteLogin(userId, "access-" + logins);
    }

    @Override
    public List<KiteInstrument> instruments(String accessToken, String exchange) throws KiteCallException {
        instrumentCalls.add(accessToken + "/" + exchange);
        if (instrumentsFailure != null) {
            throw instrumentsFailure;
        }
        return instruments;
    }
}
