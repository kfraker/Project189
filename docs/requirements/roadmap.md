# Roadmap and requirements

Upcoming work as epics and stories, in the order it's planned. Each story is done when its acceptance criteria are met. Finished work moves to the [changelog](../../CHANGELOG.md), and the reasoning behind big choices is in the [decision log](../decisions.md).

Sizes: **S** is about one sitting, **M** is a couple of sittings.

## Epic 1: Foundations
*Status: done, released in v4.1.0.*

- **1.1 Repo basics** (S). Done: the repo links to the live site and is licensed under MIT.
- **1.2 Dependency alerts** (S). Done: alerts are on, and weekly update checks target `dev` so updates pass the full test suite first.
- **1.3 Documented rollback** (S). Done: the README has steps for undoing a bad release, tested on the live site.
- **1.4 Decisions and requirements in the repo** (S). Done: this file and the decision log are published, and we keep them current.

## Epic 2: Complete the CI/CD pipeline
*Status: done.*

- **2.1 Confirm the approach** (S). Done: Vercel's Deployment Checks is available on this hosting plan.
- **2.2 Protect the main branch** (S). Done: changes reach `main` only through a pull request that has passed the test suite, and a direct push was tested and refused.
- **2.3 Deploys wait for tests** (M). Done: the `test` check is required before production goes live.
- **2.4 Prove and document it** (S). Done: a failing pull request couldn't merge, a passing release went live only after its tests finished, a failure after merging left the live site unchanged, and the docs are updated.

## Epic 3: Consistent code
*Status: done.*

- **3.1 Formatting and lint** (M). Done: the existing code is cleaned up with no behavior change, and CI fails on new violations.

## Epic 4: Fast and works on every screen
*Status: done.*

- **4.1 Fast first load** (M). Done: Home's download fell from 4.57 MB to 0.69 MB, images are sized to how they're displayed, unneeded downloads are gone, static files are cached, and plates appear whole.
- **4.2 Performance budget** (S). Done: CI fails if a page's download size, request count or Largest Contentful Paint (2.5 s on emulated 4G) goes past its limit, and tests prove the check trips.
- **4.3 Phone and tablet tests** (M). Done: key flows run at two phone sizes, a tablet and a sideways phone with touch, in Chromium's emulation. The one bug found, Home's Log Workout window not being compact on small phones, is fixed.

- **4.4 User flow coverage** (M). Done: 19 user flows are listed in `tests/flows.toml` and tagged to the tests that prove them, by device. Each CI run reports flow coverage with the gaps named, and fails if a test names an unlisted flow or a covered flow loses its test. Starting point: 37 of 57 flow-device pairs (65%); see [docs/user-flows.md](../user-flows.md).

- **4.5 Dates in every time zone** (M). A streak bug appeared when the clocks changed, and CI runs in UTC so it couldn't catch it. **Done when:** date handling is reviewed in the browser and on the server, and key date flows are tested across time zones and clock changes.
  - **4.5a Page dates.** Done: the browser works out every calendar date in the visitor's own time zone. This fixed a Weigh-ins freeze east of UTC, charts and weekly views a day off there, and three clock-change slips. It's tested in four time zones, and a lint rule stops the UTC conversion coming back.
  - **4.5b The server's "today"** (S). Done: Home and Weigh-ins send the visitor's date with their stats requests, and the server uses it when it's within a day of its own. This fixed the Weigh-ins streak dropping to 0 every US evening. Tests pin the server's date to cover the evening case.

- **4.6 Close the phone and tablet flow gaps** (M). Done: the 10 flows 4.4 found tested only on desktop now have touch tests at two phone sizes and a tablet, so flow coverage is 57 of 57. The one bug found, the profile picture picker hanging off phone screens, is fixed.

## Epic 5: Keeping it running
*Status: done, released in v4.3.0.*

No new accounts or services: checks run on GitHub Actions and backups stay on Neon (see the decision log, 2026-11-05).

- **5.1 Health check** (S). A `/health` address that runs a quick database query and answers "ok", or a 503 error if the database can't be reached. No sign-in needed, never cached, and it gives away no details. Also raises the coverage floor to the latest full run. Done: 8 tests cover the healthy case, the database being down, a failed query and nothing sensitive in the response, and the floor is now 76.0% for page code and 77.4% combined.
- **5.2 Daily uptime and error check** (S). A GitHub Action runs once a day (and on demand). It checks `/health`, the login page and the other public pages on the live site, and fails if any is down or returns a server error, so GitHub emails the owner. GitHub only runs scheduled and manual workflows from `main`, so the live proof happens at release (5.5). Done: 8 checks, run against the app on a local port in 12 tests, pass when it's healthy and fail when the database is down, a page is missing, the address is broken or a page answers wrongly. Run against the live site before release, it failed only on `/health`, which isn't live yet.
- **5.3 Backup plan** (S). The spike found Neon's free plan keeps 6 hours of history and one manual snapshot that never renews, so a daily GitHub Action now keeps that snapshot fresh. Done: the [restore runbook](../restore.md) is in the repo, the decision log records what's covered and the gap, and 12 tests prove the job replaces only its own snapshot, waits for Neon to finish and fails loudly without leaking the key. Like the uptime check, its live proof happens at release (5.5).
- **5.4 Prove the restore** (S). Restore into a throwaway Neon branch, compare row counts with production, time it, then delete the branch. Done: on 2026-11-16 both instant restore and the daily snapshot restored into throwaway branches with every table matching production, in 10.7–12.7 seconds, and the results are in the [runbook](../restore.md#proven-restore). The test found that the production branch also holds the Faceless Channels database, so a whole-branch restore would roll both apps back, and the runbook now warns about this.
- **5.5 Release v4.3.0** (S, needs approval). Done: v4.3.0 is live, tagged and published as a GitHub Release, and `/health` answers "ok" on the live site. On 2026-11-25 a manual run of the daily check passed on the live site, a run pointed at a broken address failed on all five pages and GitHub's failure email arrived, and a manual backup run replaced the old snapshot, leaving one fresh one in Neon.

## Epic 8: Demo mode
*Status: in progress, moved ahead of Epics 6 and 7 on 2026-12-07 (see the decision log). Goal: anyone can try the full app in one click, with no sign-up.*

Order of work: 8.1, 8.2, 8.3, 8.4, 8.5, 8.9, 8.6, 8.7, then release v4.4.0. 8.9 must be done before the demo button goes live. 8.8 follows in a later release.

- **8.1 A separate demo database** (S). Done: demo sessions use their own Neon project (`sweatequity-demo`, with `main` for the live demo and `dev` for local work and previews), never fall back to the main database, and the app refuses to start if both settings point at the same database. 12 tests prove it, in CI and against the demo `dev` branch.
- **8.2 Temporary accounts** (S). Done: demo accounts get an expiry time and real accounts never do, and a demo account can't be created outside a demo session. Signing in with Google during a demo now saves the real account to the main database, not the demo one. 7 tests prove it.
- **8.3 Realistic mock data** (M). Done: a demo account gets four months of history ending yesterday (steady progress with a plateau, an unbroken 3-week streak, about 60 varied workouts, notes and a complete fighter profile), with today left open to log. Setup takes about 0.4 seconds, down from 74. 8 tests prove it, including a 2-second limit against the demo database.
- **8.4 Start a demo** (S). Done: each visitor gets their own temporary account full of mock data, and can't see anyone else's changes. Only the page's own script can start a demo, so links, crawlers and self-declared bots can't create accounts. At most 20 demos run at once, and visitors arriving together can't go over that; the next visitor sees "The demo is busy right now. Please try again in a few minutes." 19 tests prove it.
- **8.5 End and wipe** (M). Done: logging out wipes the demo account and all its data straight away. Every page or request keeps the demo going for another 5 minutes, so refreshing and changing pages work. A visitor who just closes the page has their demo end 5 minutes after their last activity; the account is wiped the next time anyone starts or leaves a demo, and their next click goes back to sign-in. Settings saved in the browser now always match the signed-in account, so nothing carries over between accounts or demos. 29 tests prove it, on desktop, phone and tablet.
- **8.9 Hardening for public visitors** (M). The public-facing part of 7.1, pulled forward because the demo lets anyone in. Done: requests over 16 KB are refused, and every input has limits (sensible weights and calories, dates from 1900 to today, short notes and settings, at most 50 workouts a day), so odd input gets a clear error instead of a crash or a bloated database. The sign-in cookie is hidden from scripts and other sites and only travels over HTTPS. Every response carries security headers, including a policy that only lets the app's own scripts run. A test reads every route from the app and proves each one shows a user only their own data and can't change anyone else's; a new route fails it until it's checked.
- **8.6 Landing page with a demo choice** (S). Done: the sign-in page is now a landing card with the same look and "Sweat Equity" title, and two buttons: a bright Try the demo, then Sign in. Sign in swaps the card to the Google sign-in, with a Back button (Escape works too). Both views are exactly the same card size, so switching doesn't jump. Try the demo shows "Setting up…" and then opens Home; if the demo is busy, the card says so and the visitor can try again. It works by mouse, touch and keyboard, and Sign in still works without scripts. 15 browser tests prove it on desktop, two phone sizes and tablet.
- **8.7 Demo indicators** (S). Done: demo accounts show a bright DEMO badge next to the page title on every page, and the menu's Log Out becomes End Demo. Tapping either asks "End the demo?" first, with Keep exploring as the safe choice; ending wipes the demo and returns to the landing card. Real accounts see no change. It works by mouse, touch and keyboard (Escape cancels), and the title and badge fit on one line down to the smallest phones. 27 tests prove it, on desktop, two phone sizes and tablet.
- **8.8 Video-game character tour** (M, later release). The headband-and-mustache character pops up with a chat bubble and types out his lines while the page dims and a neon ring highlights what he's talking about. About five stops, ending on Home. Adds Replay Tour to the demo menu. **Done when:** it can be completed, skipped and replayed at desktop and phone sizes, with keyboard, screen reader and reduced-motion support, and the app works normally afterward.

## Epic 7: Ready for public visitors
*The public-facing hardening moved into 8.9.*

- **7.1 Security review** (M). **Done when:** a full review is complete and its findings are resolved, beyond what 8.9 covered.
- **7.2 Hosting secrets** (S). **Done when:** database credentials are rotated and stored as hidden secrets.

## Epic 6: Accessibility checks
*Status: on hold since 2026-11-26, until the demo is live.*

- **6.1 Automated accessibility tests** (M). **Done when:** every page is checked automatically against WCAG 2.2 AA in CI, and issues found are fixed or deliberately deferred.
