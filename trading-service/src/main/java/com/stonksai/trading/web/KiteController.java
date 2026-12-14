package com.stonksai.trading.web;

import java.net.URI;
import java.sql.SQLException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Locale;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import com.stonksai.trading.kite.KiteCallException;
import com.stonksai.trading.market.FeedManager;
import com.stonksai.trading.market.FeedStatus;
import com.stonksai.trading.market.Market;
import com.stonksai.trading.session.KiteSessionService;

/**
 * The daily login and a status page, on this PC only (the port is published on 127.0.0.1).
 *
 * <ul>
 *   <li>/kite/login sends you to Zerodha's own login page (your password and 2FA go to Zerodha,
 *       never here).</li>
 *   <li>/kite/callback is the app's redirect URL: Zerodha sends the one-time request token here,
 *       and it is exchanged for the day's access token at once (it lasts only a few minutes).</li>
 *   <li>/kite/status shows the login and the live feed.</li>
 * </ul>
 */
@RestController
public class KiteController {

    private static final DateTimeFormatter TIME = DateTimeFormatter.ofPattern("HH:mm 'on' EEE d MMM", Locale.ENGLISH);

    private final KiteSessionService sessions;
    private final FeedManager feeds;
    private final Clock clock;

    public KiteController(KiteSessionService sessions, FeedManager feeds, Clock clock) {
        this.sessions = sessions;
        this.feeds = feeds;
        this.clock = clock;
    }

    @GetMapping("/")
    public ResponseEntity<String> home() {
        return redirect("/kite/status");
    }

    @GetMapping("/kite/login")
    public ResponseEntity<String> login() {
        if (!sessions.configured()) {
            return page(HttpStatus.SERVICE_UNAVAILABLE, "Kite isn't set up",
                    "<p>Set <code>KITE_API_KEY</code> and <code>KITE_API_SECRET</code> in <code>.env</code> at the "
                            + "repository root, then run <code>docker compose up -d</code>.</p>");
        }
        return redirect(sessions.loginUrl());
    }

    @GetMapping("/kite/callback")
    public ResponseEntity<String> callback(@RequestParam(name = "request_token", required = false) String requestToken,
                                           @RequestParam(name = "status", required = false) String status) {
        if (!sessions.configured()) {
            return login();
        }
        if (!"success".equals(status) || requestToken == null || requestToken.isBlank()) {
            return page(HttpStatus.BAD_REQUEST, "The login didn't finish",
                    "<p>Zerodha sent back status <code>" + escape(String.valueOf(status)) + "</code> without a request token. "
                            + "<a href=\"/kite/login\">Log in again</a>.</p>");
        }
        try {
            KiteSessionService.LoginResult result = sessions.login(requestToken.strip());
            StringBuilder body = new StringBuilder();
            body.append("<p>Logged in as <b>").append(escape(String.valueOf(result.session().userId())))
                    .append("</b>. The login lasts until ").append(time(result.session().validUntil())).append(".</p>");
            if (result.beforeIssue()) {
                body.append("<p class=\"warn\">Zerodha flushes every login at 07:30 and issues new ones from 07:35: this one ")
                        .append("will stop working at 07:30. <a href=\"/kite/login\">Log in again after 07:35</a>.</p>");
            }
            body.append("<p>Live prices run on trading days from 09:00 to 15:35. <a href=\"/kite/status\">Status</a></p>");
            return page(HttpStatus.OK, "Logged in", body.toString());
        } catch (KiteCallException e) {
            return page(HttpStatus.BAD_GATEWAY, "Kite refused the login",
                    "<p>" + escape(e.getMessage()) + "</p><p>The request token lasts only a few minutes and works once. "
                            + "<a href=\"/kite/login\">Log in again</a>.</p>");
        } catch (SQLException e) {
            return page(HttpStatus.INTERNAL_SERVER_ERROR, "Couldn't save the login",
                    "<p>" + escape(e.getMessage()) + "</p><p><a href=\"/kite/login\">Log in again</a>.</p>");
        }
    }

    @GetMapping("/kite/status")
    public ResponseEntity<String> status() {
        FeedStatus s = feeds.status();
        StringBuilder rows = new StringBuilder();
        row(rows, "Live prices", s.state().code().replace('_', ' ') + " (" + s.state().description() + ")");
        row(rows, "Login", s.sessionUser() == null ? "none today: <a href=\"/kite/login\">log in</a> (after 07:35)"
                : escape(s.sessionUser()) + ", until " + time(s.sessionUntil()));
        row(rows, "Instruments", s.instrumentsDay() == null ? "not loaded yet"
                : s.subscribed() + " in the feed (" + s.instrumentsDay() + ")"
                        + (s.missing().isEmpty() ? "" : "; not in Kite's list: " + escape(String.join(", ", s.missing()))));
        row(rows, "Full mode", s.fullMode().isEmpty() ? "none" : escape(String.join(", ", s.fullMode())));
        row(rows, "Data", s.instrumentsWithData() + " instruments, last tick "
                + (s.lastTickAt() == null ? "never" : Duration.between(s.lastTickAt(), clock.instant()).toSeconds() + " s ago"));
        row(rows, "Holidays known", String.valueOf(s.holidays()));
        if (s.lastError() != null) {
            row(rows, "Last error", escape(s.lastError()));
        }
        return page(HttpStatus.OK, "stonksAI trader", "<table>" + rows + "</table><p><a href=\"/actuator/health\">Health</a></p>");
    }

    private static void row(StringBuilder rows, String label, String value) {
        rows.append("<tr><th>").append(label).append("</th><td>").append(value).append("</td></tr>");
    }

    private static String time(Instant instant) {
        ZonedDateTime local = instant.atZone(Market.ZONE);
        return TIME.format(local);
    }

    private static ResponseEntity<String> redirect(String url) {
        return ResponseEntity.status(HttpStatus.FOUND).location(URI.create(url)).build();
    }

    private static ResponseEntity<String> page(HttpStatus status, String title, String body) {
        String html = "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>" + escape(title) + "</title><style>"
                + "body{font-family:system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;line-height:1.5}"
                + "th{text-align:left;padding-right:1rem;vertical-align:top}.warn{color:#9a3412}</style></head><body><h1>"
                + escape(title) + "</h1>" + body + "</body></html>";
        return ResponseEntity.status(status).contentType(MediaType.TEXT_HTML).body(html);
    }

    static String escape(String text) {
        StringBuilder out = new StringBuilder(text.length());
        for (char c : text.toCharArray()) {
            switch (c) {
                case '<' -> out.append("&lt;");
                case '>' -> out.append("&gt;");
                case '&' -> out.append("&amp;");
                case '"' -> out.append("&quot;");
                case '\'' -> out.append("&#39;");
                default -> out.append(c);
            }
        }
        return out.toString();
    }
}
