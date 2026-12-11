# Changelog

## Unreleased

### Added
- Demo database routing (story 8.1). The optional `DEMO_DATABASE_URL` names a separate database for demo visitors (a separate Neon project, so demo traffic can't use up production's compute allowance). `get_db()` connects demo sessions (`session["demo"]`) to it and everyone else to `DATABASE_URL`. A demo session never falls back to the main database: with `DEMO_DATABASE_URL` unset it raises `DemoUnavailable`, which clears the session and returns 503 `{"error": "demo unavailable"}` for `/api/` routes or redirects pages to `/login`. The demo database is migrated on its first use in each process rather than at startup, so cold starts don't wake it. The app refuses to start if `DEMO_DATABASE_URL` names the same host, port and database as `DATABASE_URL` (the error doesn't include either URL). `tests/test_demo_database.py` (12 tests) covers: demo saves landing only in the demo database, a demo user not seeing the main database's user with the same id, real sessions unchanged, refusal without fallback (no connection opened) for API and page requests, migrating once, the same-database comparison, and the startup guard. CI creates a second database (`sweat_demo_test`) in its Postgres container; locally the three tests that need it skip until `DEMO_DATABASE_URL` is set, and fail in CI if it's missing. Environments: the demo database is the Neon project `sweatequity-demo` (Postgres 18, us-east-1), created through Vercel's Neon integration. Production gets `DEMO_DATABASE_URL` from that connection (prefix `DEMO`, Production only, no per-deployment branches, not required for deploys); the `dev` preview and local `.env` point at its `dev` branch. All 12 tests pass locally against that branch.
- Temporary accounts (story 8.2). Migration 2 adds `users.expires_at` (`TIMESTAMPTZ`, nullable) and a partial index on it for rows where it's set. Real accounts leave it empty: existing rows get `NULL`, and Google sign-in never sets it. `create_demo_user(conn)` creates a demo account named `demo-<16 hex>` that expires `DEMO_SESSION_TIMEOUT` (5 minutes) after creation, using the database's clock, and raises `RuntimeError` outside a demo session, so a temporary account can't be created in the main database. Story 8.5 will extend and enforce the expiry. `tests/test_temporary_accounts.py` (7 tests) covers the column, new and returning Google accounts staying permanent, the expiry on demo accounts, two demo accounts being separate, refusal outside a demo session, and the fix below. `demo_client` now creates its user with an expiry and moves the id sequence past it. The migration tests expect versions `{1, 2}`.
- Demo mock data (story 8.3). New module `demo_data.py`: `seed_account(conn, user_id, today)` replaces an account's rows in `weights`, `workouts`, `workout_day_notes`, `settings` and `preferences` with 120 days of history ending the day before `today` (the visitor's date, so story 8.4 can pass `_visitor_today()`), and commits. The history: weight down from about 232 to 208 lbs (104 weigh-ins) with a plateau around days 55–66, about 15% missed days and a 3-day gap early on, every day logged over the last 21, 8 weigh-in notes, 59 workouts across 9 types (4 with a note), 7 day notes, starting weight 232 and goal 189, and a complete fighter profile (name, goal mode, sex, date of birth, height, activity level), so the goal-date estimate shows. Today is left empty. The output is deterministic (fixed seeds). It writes with one batched `executemany` per table in a single transaction: about 0.4s against the demo `dev` branch on Neon, down from 74s through the API. `kg` values use the API's own conversion. `tests/test_demo_data.py` (8 tests) covers the plan (ends yesterday with no recent gaps, trends down with a plateau and notes, varied workouts never on today, repeatable), every page's API showing the data (weights, home stats streak, weekly kcal and trend, settings, preferences, workouts, day notes), today left open, seeding replacing only that account's data, and a 2-second limit timed against the demo database.
- Starting a demo (story 8.4). `POST /api/demo/start` clears the session, marks it as a demo, creates a temporary account with `create_demo_user` and fills it with `demo_data.seed_account` ending the day before the visitor's date (`?today=`), then signs the session in and returns `{"redirect": "/"}`. The session cookie isn't permanent, so it ends when the browser closes. Crawlers can't create accounts: it accepts only POST (a GET is 405) with `X-Requested-With: fetch`, a header links, crawlers and other sites' forms can't send without the page's script, and rejects self-declared bots by user agent (bot, crawl, spider, slurp, facebookexternalhit, preview, curl, wget, python-requests) with 403. New `/robots.txt` disallows `/api/`. At most `DEMO_MAX_ACTIVE` demo accounts (default 20, optional env var) can be unexpired at once. A transaction-level advisory lock (`pg_advisory_xact_lock`) held from the count until `create_demo_user` commits stops visitors arriving together from going over it. When it's full, the response is 503 `{"error": "demo full", "message": "The demo is busy right now. Please try again in a few minutes."}` with `Retry-After: 300`, and the session is cleared. If seeding fails, the new account is deleted and the session cleared before the error is raised. With demo mode off, the existing `DemoUnavailable` handler returns 503. `tests/test_start_demo.py` (19 tests) covers: a new account full of data, two visitors kept apart (each one's new weigh-in and workout invisible to the other), nothing reaching the main database, the history ending yesterday on the visitor's clock, a real session being replaced, GET and header-less POST refused, five bot user agents refused, robots.txt, the friendly limit message, expired demos not counting, six visitors at once with a limit of 3 (exactly 3 get in; the test fails 3 of 3 times with the lock removed), demo mode off, a failed setup leaving no account, and the 5-minute expiry. New `demo_db` fixture wipes both test schemas; `demo_client` builds on it.
- Ending and wiping demos (story 8.5). `wipe_demo_account(conn, user_id)` deletes one demo account and its rows in every `demo_data.TABLES` table; `sweep_expired_demos(conn)` does the same for every account past its expiry. Both only ever match accounts with an `expires_at` (never real ones), and raise `RuntimeError` outside a demo session, so nothing in the main database is wiped this way. `/logout` in a demo session wipes the account straight away and sweeps lapsed ones; if the demo had already lapsed or demo mode is off, it just signs out. `get_db()` now keeps a demo alive: for a demo session with a `user_id`, it moves `expires_at` to `now() + DEMO_SESSION_TIMEOUT` (5 minutes) on every connection, but only while it hasn't lapsed. Once it has, the demo can't be revived: the new `DemoEnded` is raised, and its handler clears the session and returns 401 `{"error": "demo ended"}` for `/api/` routes or redirects pages to `/login`. Visitors who close the page never log out, so their lapsed accounts are wiped the next time anyone starts a demo (`/api/demo/start` sweeps before taking the limit lock, so lapsed demos never hold a place) or logs out of one. Starting a new demo from inside a demo wipes the old account first. Page side: `shell.js` wraps `window.fetch` so a 401 from `/api/` sends the visitor to `/login` (for a lapsed demo or a lapsed session); `fetch` is on router.js's `APP_WIDE` list. `base.html`'s preference hydration now removes saved settings (`fight_*`, `pref_*`, `chart_*`, except the device-only `pref_section_*`) that the signed-in account doesn't have, so another account's or a demo's settings never carry over in the same browser. New flow `end-demo`. `tests/test_end_demo.py` (21 tests) covers: the wipe list matching every table with a `user_id` column, logout wiping immediately and leaving other demos alone, logging out of a lapsed demo, logout sweeping, each page and API request pushing the expiry back, refreshing and changing pages, a lapsed demo ending with 401 or a redirect and not being revived, lapsed demos wiped on the next start, starting over, the 5-minute lifetime, wiping never touching accounts without an expiry, refusal outside a demo session, and real accounts never getting an expiry; 14 fail against the previous code. `tests/browser/test_demo_session.py` (8 tests, desktop, phone and tablet) covers logging out wiping the demo, a lapsed demo returning to sign-in on the next request, a demo surviving refreshes and page changes, and stale settings being removed; the last two fail without the page-side changes.
- Hardening for public visitors (story 8.9). **Request size:** `MAX_CONTENT_LENGTH` is 16 KB (the largest real request, a 500-character note, is about 3 KB); larger requests get 413 `{"error": "request too large"}` before the body is read. **Inputs:** every JSON route reads its body through `_json_body()`, which treats anything but a JSON object as empty, so lists, numbers and broken JSON get a 400 rather than a 500. `_number()` refuses `true`/`false`, NaN and infinity. Weights and goal settings must be at most 1500 lbs; workout calories must be a whole number from 0 to 20,000, and duration a whole number (not `true`); workout notes are cut to 500 characters like the other notes. Saved dates must fall between 1900-01-01 and tomorrow on the server's clock (`_date_in_range`, for weigh-ins, weigh-in notes, workouts and day notes; the pages never offer a future date, and tomorrow covers visitors ahead of UTC). A day holds at most 50 workouts. `/api/setting` accepts only `goal_weight` and `starting_weight`, the two keys the pages use. Preference keys must be 1–64 lowercase letters, digits or underscores, values at most 500 characters, and an account keeps at most 100 preferences (updating an existing one still works at the limit). `DELETE /api/weight/<date>` now checks the date. **Session cookie:** `HttpOnly`, `SameSite=Lax` (Lax so Google's sign-in redirect keeps it), and `Secure` on Vercel (`_served_over_https()` reads `VERCEL`; local runs are plain HTTP). **Security headers** on every response: a Content Security Policy (scripts only from this site, the pinned Chart.js file and a per-response nonce on `base.html`'s one inline script; no `unsafe-inline` or `unsafe-eval` for scripts; inline styles allowed, as the templates use style attributes throughout; fonts from Google Fonts; no framing, plugins or `<base>`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, a `Permissions-Policy` turning off camera, microphone, location, payment and USB, `Cross-Origin-Opener-Policy: same-origin`, and HSTS (two years) over HTTPS. `tests/test_hardening.py` covers each limit and header. `tests/test_every_route_isolation.py` reads the route list from the app and fails if a route isn't classified; for every route that reads account data, a second user's response is identical before and after the first user gets a full history plus marker rows (and the first user's own view shows the markers, so a leak would show), and for every route that changes data, the second user aiming it at the first user's day, keys and workout ids leaves the first user's rows unchanged. `tests/browser/test_security_policy.py` runs pages in a browser context that enforces the policy: an injected inline script is blocked and reported, and the sign-in page, every app page, both weigh-in charts and in-page navigation run with no violations or console errors. The other browser tests now set Playwright's `bypass_csp`, because `wait_for_function` uses eval, which the policy blocks. Older tests that saved made-up setting keys (`start`, `goal`) now use the real ones, and the health check's no-leak test ignores the `@` in the Chart.js URL.
- Landing card with a demo choice (story 8.6). `templates/login.html` (served at `/login` and signed-out `/`) is now a landing card with the same look and title, holding two views stacked in one grid cell (`.login-views`), so the card is always the size of the larger view and switching never changes its size. The hidden view uses `visibility: hidden`, which keeps its space but takes it out of the tab order and the accessibility tree. **Landing view:** a subtitle, a filled **Try the demo** button and an outlined **Sign in**. Sign in is a link to `/auth/google`, so signing in still works if the script doesn't load. **Sign-in view:** today's Sign in with Google button and a **Back** button; Escape also goes back, and focus moves to Google or back to Sign in on each switch. New `static/js/login.js` (loaded with `static_url`, so the policy from 8.9 allows it with no inline script) handles the views and starts a demo: `POST /api/demo/start?today=<visitor's date>` with `X-Requested-With: fetch`, then follows the returned redirect. While it works, Try the demo reads "Setting up…" and both buttons are `aria-disabled` (not `disabled`, so keyboard focus stays put) and ignore presses. A 503's message ("The demo is busy…") or a general error appears in a `role="alert"` line and the button comes back. Returning with the browser's Back button resets it. The primary button is `#e0105f` with white text (4.8:1). Button transitions name their properties rather than `all`: `visibility` is inherited, and a button transitioning it from hidden can't take focus. Reduced motion turns off the pop-in, fades and hover shift. New flow `try-demo`. `tests/browser/test_landing.py` (15 tests on desktop, phone, a 320px phone and tablet) covers the card being exactly the same size in both views, Sign in and Back by click and tap, Try the demo opening Home as a demo account, the Setting up state ignoring repeat presses and sending the visitor's date and header, the busy message and a failed request, the whole card by keyboard, the hidden view staying out of the tab order, and Sign in reaching Google with scripts off. `tests/test_landing_page.py` checks the markup, the versioned script and the request the script sends. Browser tests that expected the Google button straight after signing out now expect the landing card, and the phone fit test also taps through to the sign-in view.
- Demo indicators (story 8.7). A context processor sets `is_demo` (a demo session with a signed-in account). For demo accounts only, `templates/base.html` wraps the header title region in `.site-title-wrap` with a `#demo-badge` button (`DEMO`, `aria-label="Demo account: end demo"`, `aria-haspopup="dialog"`, at least 24 px tall for WCAG 2.5.8), and the menu's `#menu-logout-btn` reads End Demo and carries `data-end-demo`. Real accounts get exactly the old markup. Both the badge and End Demo call `confirmEndDemo()` in `static/js/shell.js`, which reuses the shared confirm dialog ("End the demo?", End Demo / Keep exploring) with a focus trap, focus on Keep exploring, Escape to cancel and focus returned to the badge or menu button; End Demo goes to `/logout`, which wipes the account (story 8.5). On phones the title keeps to one line (`white-space: nowrap`, `clamp(13px, 4.1vw, 22px)`) and the badge is narrower, so both fit beside the page buttons down to 320 px. `tests/test_demo_indicators.py` (7) checks the markup for demo and real accounts on every page; `tests/browser/test_demo_indicators.py` (20) checks the badge on every page at desktop, two phone sizes and tablet without overlapping the title, page buttons or stats, both ways to end the demo, Keep exploring, the keyboard path, and that real accounts see no badge and Log Out still signs out straight away. `test_logging_out_wipes_the_demo` now confirms the question first.

### Fixed
- Several inputs could break or bloat the database (story 8.9): `"NaN"`, `"Infinity"` and the JSON `NaN` literal were saved as weights and goals; a calorie count past the database's integer range caused a 500; a JSON list as the body, or a number as a day note's date, caused a 500; workout notes, setting keys and preference keys and values had no length limit. Each has a test in `tests/test_hardening.py` that fails against the previous code.
- Saved settings carried over between accounts in the same browser. Pages copy the account's preferences into `localStorage` but never removed ones the account didn't have, so after switching accounts (or ending a demo) the previous account's date of birth, units or chart choices could still apply. Hydration now removes them. `test_settings_from_another_account_dont_carry_over` fails without the fix.
- Local test runs could leave the test schema mid-request. Neon's pooled URLs hand each transaction to any free server connection, and `SET search_path` belongs to one connection, so after a commit a query could run against `public` instead (about 1 transaction in 8 when other connections were using `public`). Story 8.5's expiry bump commits at the start of every demo request, which surfaced it: in one full run a browser test got `relation "weights" does not exist` from `/api/home-stats` and `/api/weight/stats`. `tests/conftest.py` now rewrites both URLs to Neon's direct endpoint (drops `-pooler` from the host) for tests. Production always uses `public`, the default, and CI's plain Postgres has no pooler, so neither was affected. `tests/test_test_connections.py` (4 tests: parallel requests that commit, alongside connections using `public`, stay in the test schema on both databases; neither URL is pooled) fails 4 of 4 without the fix. The time zone browser tests now save the weekly mode through `/api/preference` rather than `localStorage`, since hydration removes settings the account doesn't have.
- Signing in with Google during a demo session would have saved the real account to the demo database, where it gets wiped, and kept the session in demo mode. The callback now clears the session before it opens the database. The test fails without the fix.

### Changed
- `tools/sandbox/seed_mock_data.py` now calls `demo_data.seed_account` instead of posting each row through the API, so the sandbox gets the same data as a demo account in about 2 seconds instead of 74. Its plan tests moved to `tests/test_demo_data.py`; `tests/test_sandbox_seed.py` keeps the refuse-outside-the-sandbox tests.
- Roadmap: demo mode (Epic 8) moved ahead of Epics 6 and 7, with the public-facing hardening as story 8.9 before the demo goes live, the landing card as 8.6, and the tour (8.8) moved to a later release. Decision log entry added.
- CI tests against Postgres 17 (production) and 18 (demo) in a matrix instead of Postgres 16 alone. The 17 job keeps the name `test`, the check main's branch protection requires; the 18 job is `test (Postgres 18)`. Codecov uploads come from the 17 job only, and artifact names carry a `-pg17`/`-pg18` suffix so the two jobs don't collide.

### Security
- Lint tooling (`tools/lint`, dev-only, never deployed): `npm update cross-spawn` moved it from 7.0.6 to 7.1.2 (GHSA-m6qr-m48x-3xhh, argument injection on Windows). ESLint and Prettier checks still pass, and `npm audit` reports 0 vulnerabilities in both `tools/lint` and `tools/coverage`.
- Coverage tooling (`tools/coverage`, dev-only, never deployed): `npm audit fix` updated minimatch to 11.0.11, and a `glob` override (`^14.0.6`, now 14.0.8) replaces the vulnerable 13.0.7 that c8 12's `test-exclude` pulls in (GHSA-qxr8-q827-836c, GHSA-c6wh-w8c3-cv3g). `npm audit` reports 0 vulnerabilities and the coverage report still runs.

## 4.3.0 (2026-11-25)

### Added
- `GET /health` for the upcoming daily uptime check. It opens a database connection and runs `SELECT 1`, returning `ok` (200) or `unavailable` (503) as `text/plain` with `Cache-Control: no-store`. It needs no sign-in, sets no cookie, and keeps failure details out of the response; they go to the server log (`app.logger.exception`). `tests/test_health.py` (8 tests) covers the healthy case, a refused connection, a failed query (the connection is still closed), HEAD requests, and no connection details, error text or cookies in the response.
- Daily uptime and error check. `.github/workflows/uptime.yml` runs `tools/uptime/check_site.py` once a day (13:17 UTC) and on demand, with an optional `base_url` input. The script uses only the standard library, doesn't follow redirects, and allows 30 seconds per request with no retry. It checks `/health` (200, `ok`), `/` and `/login` (200, with the sign-in button), `/static/style.css` (200), `/workouts` and `/weights` (302 to `/login`), `/api/weights` (401) and `/auth/google` (302 to `https://accounts.google.com/`). It exits 1 on any failure, so GitHub emails the owner, and logs only each check's status, never page content. `tests/test_uptime_check.py` (12 tests) runs it over real HTTP against the app on a local port (all checks pass; database down fails only `/health`; a missing page fails), against an unused port (every check fails), and against faked responses: a server error whose page content isn't echoed, a page missing its sign-in button, sign-in redirects to the wrong place, and exit codes.

- Daily database snapshot. `.github/workflows/backup.yml` runs `tools/backup/snapshot.py` once a day (07:41 UTC) and on demand, one run at a time. Through the Neon API it lists snapshots, deletes the previous `daily-*` one (the free plan allows one manual snapshot), takes `daily-YYYY-MM-DDTHHMMZ` of the production branch, waits for each Neon operation to finish (5-second polls, 300-second limit, retrying 423 Locked), and confirms the new one is listed. It never deletes a snapshot it didn't make: any other snapshot stops the run before anything changes. Settings come from the `NEON_API_KEY`, `NEON_PROJECT_ID` and `NEON_BRANCH_ID` secrets; output is limited to status codes and snapshot names. Standard library only. `tests/test_backup_snapshot.py` (12 tests) runs it against a fake Neon: first run, replacing yesterday's, leaving someone else's snapshot alone, a failed or stalled operation, a snapshot missing afterwards, retrying a busy project, API errors, Neon unreachable, the key sent only in the header and never echoed, and missing settings.
- `docs/restore.md`, the restore runbook: what's covered (6 hours of instant restore plus the daily snapshot) and what isn't, what to do first when data goes wrong (disable the backup workflow so the good snapshot isn't overwritten), restoring from either, checks afterwards, and one-time setup.

- Restore proof (`docs/restore.md`, Proven restore). On 2026-11-16 both restore methods were run against production through the Neon API, each into a throwaway branch that was then deleted: instant restore from 5 minutes earlier, and the `daily-2026-11-16T0504Z` snapshot. Row counts matched production on every table in both databases (`neondb`: 7 tables, 91 rows; `faceless_channels`: 16 tables, 31 rows). A usable restored copy took 10.7–12.7s, including branch and compute creation, the cold start and counting. Done with a one-off script that isn't in the repo; it printed only names, counts and timings.

### Changed
- `docs/restore.md` now warns that the production branch also holds the Faceless Channels database (`faceless_channels`). A whole-branch restore rolls both apps back, so the runbook says to restore into a new branch and copy back only `neondb` when just Sweat Equity's data is wrong.
- Coverage baseline raised to the current full run: page code 75.4% → 76.0%, combined 76.7% → 77.4% (Python unchanged at 99.1%).

## 4.2.1 (2026-11-03)

### Fixed
- On phones, the profile picture picker was about 646px wide (four 116px pictures in a row plus padding), so on a 360–390px screen its Save button hung off the right edge. Below 720px wide the pictures now sit in a 2×2 grid with less padding, and the picker is capped at the screen width minus 32px.
- `tools/coverage/check_flows.py` crashed on a Windows console (cp1252) printing the table's ✅. It now writes UTF-8.

### Added
- Phone and tablet touch tests for the 10 flows that only had desktop tests (`tests/browser/test_mobile.py`, 30 tests): logging out, setting the goal weight, editing, deleting and noting a weigh-in from the table, deleting a workout, switching to kilograms, choosing a profile picture, filling in the fight card, and reading Insights. Each runs at 360×640, 390×844 and 820×1180 with touch. Flow coverage is now 57 of 57 flow-device pairs (100%); baseline and `docs/user-flows.md` refreshed. Two first-run failures: the profile picture picker (a real bug, fixed above) and a test mistake (the goal test didn't confirm overwriting the already-saved goal).
- User flow coverage. `tests/flows.toml` lists 19 user flows; browser tests name the flows they prove with `@pytest.mark.flow`, and `tests/flow_coverage.py` records each passing test's flows and device (desktop, or phone/tablet by the emulated screen's shorter side) to `coverage/flows.json`. `tools/coverage/check_flows.py` prints the flow-by-device table and gaps (also to the GitHub Actions run summary), writes `docs/user-flows.md` with `--update`, and fails CI if a pair in `tools/coverage/flow_baseline.json` loses its test. A test naming an unlisted flow stops the run at collection. Starting point: 37 of 57 pairs (65%), with 10 flows untested on phone and tablet. 71 existing tests tagged, plus 11 tests for the tooling.

## 4.2.0 (2026-11-03)

### Fixed
- On phones, the sign-in card filled the screen edge to edge: its padding was added on top of `width: min(360px, 90vw)`. Its pop-in bounce then briefly overflowed the screen, which made `test_login_page_fits` fail intermittently in CI depending on when it measured. The card now uses `box-sizing: border-box`, and the test waits for the animation to finish and requires a side margin.
- The server counted days from its own UTC date, which is already tomorrow for US visitors from 7–8pm. Every evening the Weigh-ins streak dropped to 0, and the 7-day average and Home's weekly calorie burn shifted a day. Home and Weigh-ins now send the visitor's date (`?today=YYYY-MM-DD`) with `/api/home-stats` and `/api/weight/stats`, and the server uses it when it's within a day of its own (`_visitor_today()`), otherwise its own date (`_server_today()`).
- East of UTC (e.g. Europe, Asia), the Weigh-ins table froze the page: `addDays` turned local midnight into a UTC date, so adding a day returned the same day and `dateRange` never ended. The daily chart, 7-day average line and weekly chart/table (rolling and calendar weeks) were also a day off there. All 11 `toISOString()` date conversions in `weights.js` now use a new local-date helper, `isoDate()` in `shell.js`.
- Insights "Largest Weekly Loss" missed a 7-day window spanning the clocks going back, and "Avg Daily Fluctuation" skipped a day pair spanning the clocks going forward, because both treated a day as exactly 24 hours. They now count calendar days with `daysApart`.
- Workouts "this week" and the date-range filter subtracted 24-hour multiples, so late in the evening in a clock-change week they started a day off. They now use a new `daysAgoISO()` helper.
- On short screens (700px tall or less), Home's Log Workout window lacked the compact layout the Workouts page has, so on a small phone "+ Add Activity" started below the visible part of the window. Home now has the same `@media (max-height: 700px)` rules.

### Added
- Server tests for the visitor's date (`tests/test_visitor_today.py`, 11 tests), with the server's date pinned, and browser tests that both pages send it.
- Time zone browser tests (`tests/browser/test_time_zones.py`, 23 tests): the Weigh-ins charts, average line, weekly views and table in Honolulu, New York, Berlin and Tokyo on a fixed date with history spanning both clock changes, plus clock-change tests for Insights and Workouts. Each failed before its fix.
- ESLint rule banning `toISOString()` in page code, pointing to `isoDate()`.
- Phone and tablet browser tests (`tests/browser/test_mobile.py`, 47 tests): 360×640, 390×844 and 820×1180 with touch, plus 640×360 landscape. They cover sideways overflow, tap targets, windows, touch logging and the custom cursor. Draft findings triaged: the cursor-after-tap failures were already fixed by the 4.1.0 touch change, and 9 failures were mistakes in the draft (wrong button ids, a heading that's never shown).
- Performance budget in CI (`tests/browser/test_performance_budget.py`). Each page loads with an empty cache under emulated 4G (10 Mbps, 40 ms), and fails on bytes received, request count, or Largest Contentful Paint over 2.5 s. Limits are about 20% above sizes measured on 2026-11-02. An unmeasured warm-up load runs first, so the test server's cold start (2.9 s on the first page) isn't counted. Two tests prove the gate trips: an oversized image and a slow network.

## 4.1.5 (2026-11-02)

### Security
- Updated Pillow, used only by the dev-time image tool (`tools/images`), from 12.3.0 to 13.0.0 to resolve 41 Dependabot advisories. It was pinned in 4.1.4 without checking its advisories. Rebuilt images are byte-identical.

## 4.1.4 (2026-11-02)

### Fixed
- Insights streaks compared dates as exactly 24 hours apart, so a 23 or 25-hour day around a clock change reset them. They now count calendar days (`daysApart` in `shell.js`), with tests pinned to both clock changes.
- Home showed the plates' shadows and text before their image loaded. Plates now stay hidden until it's downloaded and decoded (`Image.decode()`), with a 3-second limit so they can't stay hidden.

### Changed
- Home's first download fell from 4.57 MB to 0.69 MB. Profile pictures are 256px instead of 1024px, the plate and backgrounds are WebP, and hidden images (`loading="lazy"`) no longer download until shown.
- Static files now have cache headers: a year for URLs with a content hash, a day for other images. Debug mode is excluded.

### Added
- `tools/images/optimize_images.py` builds the served images from full-size originals, now kept in `design/originals/` and not deployed.
- Tests for the plate reveal, skipped downloads, cache headers, referenced images existing, and image size limits.

## 4.1.3 (2026-11-02)

### Added
- Ruff for Python, and ESLint and Prettier for page code, enforced in CI. Dependabot watches the new tools.
- Browser test for clicking a Weigh-ins table row to edit it, a flow that had no test.

### Changed
- Formatted all Python and page code, with no behavior change. CSS and templates aren't formatted.
- Marked the static file version hash as non-security (`usedforsecurity=False`). It only detects changed files.
- Reset the page-code coverage baseline from 84.5% to 75.4%, and combined from 86.1% to 76.7%. Formatting put statements on separate lines, which exposed that compressed lines had been counting as covered when a test touched any part of them. No tests were removed.

### Removed
- Dead code: `startEdit` (inline cell editing, long replaced by the weigh-in window), the `showTableConfirm` window only it used, and an unused Insights calculation.

## 4.1.2 (2026-11-01)

### Security
- Updated Python dependencies to resolve Dependabot alerts: Authlib 1.7.2 to 1.9.1, certifi to 2026.10.23, cryptography to 50.0.2, joserfc to 1.7.7, urllib3 to 2.8.0, Werkzeug to 3.1.9, plus routine updates to the other packages.
- Pinned `minimatch` to a fixed version in the dev-only coverage tools through an npm override. A moderate `glob` advisory remains in those tools; they aren't deployed, and npm's only fix would downgrade `c8` by three major versions.

### Changed
- Updated GitHub Actions to current versions (`checkout`, `setup-python`, `setup-node`, `upload-artifact`, `codecov-action`).
- Held `pyee` at 14.0.0, as Playwright requires, and told Dependabot to leave it.
- README and docs now describe the CI/CD pipeline: protected `main`, required `test` check, and Vercel Deployment Checks. Proven with three drills: a failing pull request was blocked, a passing release was held until tests finished, and a failure on `main` left production unchanged.

## 4.1.1 (2026-11-01)

### Fixed
- Weigh-in and weight card windows moved focus 50ms after opening, in `home.js` and `weights.js`, so input entered in that gap could be lost and Save would do nothing. Focus now moves as the window opens. This also removes an intermittent CI failure.

### Added
- Regression test for the focus race, and a user flow coverage story and decision in the docs.
- `main` branch protection (pull request and the `test` check required, admins included) and a Vercel Deployment Check on `test`.

## 4.1.0 (2026-10-31)

### Added
- Neon `dev` branch as a database sandbox for local development and `dev` previews; Vercel `DATABASE_URL` scoped to the `dev` preview branch as a Secret.
- `APP_ENV=sandbox` setting and `templates/_env_badge.html`: SANDBOX badge, plus a PRODUCTION DATA warning in debug mode without the setting. No badge in production.
- `tools/sandbox/seed_mock_data.py`: fills an account with mock data through the API; refuses to run unless `APP_ENV=sandbox`, and off Vercel only.
- `docs/requirements/roadmap.md` (epics, stories, acceptance criteria) and `docs/decisions.md`.
- README sections for the sandbox, and for releases and rollback (rollback and return tested on production, v4.0.0 to v3.3.2 and back).
- MIT `LICENSE`.
- `.github/dependabot.yml`: weekly grouped update checks for pip, npm and GitHub Actions, targeting `dev`.
- Tests: `tests/test_env_badge.py`, `tests/test_sandbox_seed.py`, and a browser test for the badge (610 tests in total).

### Changed
- Neon's Vercel integration now covers Production and Development only, so previews no longer receive production credentials. Previews from other branches have no database and fail safely.
- Registered the `dev` preview address as a Google sign-in callback.
- Turned on Dependabot alerts and security updates for the repo.
- Repository homepage now points to https://sweatequity.kfraker.dev.
- `.coveragerc` omits `tools/`, which was counting developer tools as app code.

### Removed
- Temporary `demo` and `test` schemas from the production database. Row counts in `public` verified unchanged.

## 4.0.0 (2026-10-31)

A major release. The front end now runs on a new page architecture, and the project gained a CI pipeline and an automated test suite that runs on every push.

### Architecture
- **In-page navigation.** The shell (header, footer, menus, custom cursor) loads once, and nav clicks swap in only the parts of the page that change. The server still renders every page in full, so refreshes, bookmarks and direct links work as before, and anything unexpected falls back to a normal page load.
- **Page lifecycle.** Each page now starts through `registerPage()` and cleans up after itself when left: event listeners, charts, observers, page-level globals, and responses that arrive too late.
- **History and accessibility.** The address bar, tab title and active nav button stay in step, including with Back and Forward. Focus moves to the new content, and the page name is announced to screen readers.
- **Transitions.** Short fades between pages and a cross-fade between backgrounds, switched off for visitors who prefer reduced motion.
- **Script organization.** Page scripts moved out of the templates into versioned JavaScript files, and Chart.js loads only on the page that needs it.

### CI pipeline and automated testing
- **591 tests**, up from about 390 server-only tests: 435 API and server tests, plus 156 Playwright tests running the real app in Chromium.
- **Browser coverage** of user flows on every page, the shared shell, page lifecycle (each page restarted 20 times with nothing piling up), and navigation (rapid clicks, Back/Forward, fallbacks). A 35-step stress test checks that pages reached in place look identical to a fresh load.
- **Automatic failure on page errors.** Any browser test fails on a JavaScript error, failed request or error response.
- **New CI pipeline.** Every push to `dev` and `main` runs on GitHub Actions: it installs the app, runs the full suite in Chromium against a throwaway Postgres database, reports coverage and enforces the coverage guard, and attaches screenshots and traces when a browser test fails.
- **Tracked coverage.** Python and JavaScript coverage are reported to Codecov, with 99.1% of Python lines, 84.5% of JavaScript lines and 86.1% combined. CI fails if coverage drops more than 0.5 points below the recorded baseline.
- **Test isolation.** Tests run in a separate database schema, and the live test server refuses all requests unless that schema is active.

### Design
- New backgrounds: a speedboat on Biscayne Bay at dusk (Home and sign-in), a boxing gym at sunrise (Weigh-ins), and a garage gym on a Miami afternoon (Workouts).
- An open-hand cursor over the Home weight plates and the note resize handle, matched to the profile picture.
- Removed about 21 MB of unused images.
- The health bar HUD and its settings are hidden for now, because its position and size don't hold up across screen widths.

### Fixed
- Windows no longer flashes its white cursor over the custom one on nav clicks.
- In the Log Workout delete checklist, ticked workouts are now the ones deleted. Previously it deleted the unticked ones.
- Saving Settings on the Workouts page no longer blanks the table.
- The Log Workout window can no longer end up under the header and footer on laptop screens, which made Save unclickable.
- "Unsaved changes" prompts now offer a working way to close without saving.
- Weigh-ins table view now gets its intended styling.
- The "Coming Soon" tip on Nutrition no longer covers the other nav buttons.
- The custom cursor no longer appears on touchscreens after a tap.

### Documentation
- Added this changelog, screenshots and a roadmap, and brought the README's setup, stack and project structure up to date.

## 3.x (July to October 2026)
- **3.3.2:** moved the chart's "max data" info icon next to the title.
- **3.3.1:** nav flicker fix, streak fixes, hover tooltips removed.
- **3.3.0:** moved the database from SQLite to Postgres on Neon.
- **3.2.0:** Google sign-in and per-user data isolation.
- **3.1.0:** hand-rolled database migration system.
- **3.0.0:** header navigation redesign and README overhaul.

## 2.x (July 2026)
- **2.8.x:** shared base template, Menu window, Quick Add, Weigh-ins rebrand, unified date range picker.
- **2.7.0:** Workouts filter menu and custom date ranges.
- **2.6.0:** Workouts staging workflow and day notes.
- **2.5.0:** goal modes: Lean Machine and Muscle Monster.
- **2.4.x:** accessibility passes against WCAG 2.2 Level AA.
- **2.3.x:** note-only rows, delete options, responsive tables.
- **2.1.0 to 2.2.x:** Weekly Summary chart, Settings toggles, note editor.
- **2.0.0:** health bar HUD and chart overlays.

## 1.x (June to July 2026)
- **1.4.0:** Insights window and goal date prediction.
- **1.3.x:** preferences saved on the server, cleaner custom cursors.
- **1.2.0:** Fight Card and themed date pickers.
- **1.1.0:** profile button and saved default settings.
- **1.0.0:** first release: weight logging, charts, table, custom cursors. Earlier prototype commits used their own `v2` to `v5` labels, unrelated to these version numbers.
