# Decision log

Key decisions behind Sweat Equity and why they were made. Newest first. Earlier entries were written up afterward from project history.

## Test on the Postgres versions the app really uses (2026-12-11)
**Decision:** CI runs the full suite twice, on Postgres 17 (the live database) and 18 (the demo database), instead of once on 16.
**Why:** the live and demo databases had moved ahead of CI, so tests passed on a version that serves no one. Both runs happen at once, so a push takes no longer to check. The Postgres 17 run keeps the name `test`, the check that main's branch protection requires, so nothing in the repo settings had to change. Coverage is uploaded from the 17 run only, so Codecov doesn't count it twice.

## Input limits instead of a rate limit for the demo (2026-12-08)
**Decision:** story 8.9 limits what each request and each account can hold (16 KB per request, at most 50 workouts a day, dates from 1900 to tomorrow, 100 saved preferences, 500-character notes), rather than limiting how many requests a visitor can make. Scripts get a strict Content Security Policy with a per-response nonce; inline styles stay allowed.
**Why:** the limits are free, need no new service, and also protect real accounts. Demo accounts already can't pile up: at most 20 run at once and each is wiped 5 minutes after its last request. Allowing inline styles avoids rewriting every template's style attributes, and styles can't run code; scripts are where the risk is. **Gap:** nothing stops one visitor sending many requests quickly. A request-rate limit is left for the 7.1 security review, which will check what Vercel's free plan offers before adding anything.

## Build demo mode before the accessibility and security epics (2026-12-07)
**Decision:** Epic 8 (demo mode) moves ahead of Epics 6 and 7. The public-facing hardening from 7.1 (input limits, secure cookies, security headers, each user seeing only their own data) becomes story 8.9, and it must be done before the demo button goes live. The sign-in page becomes a landing card offering Try the demo or Sign in. The character tour (8.8) ships in a later release.
**Why:** a demo anyone can try without signing up is what recruiters and reviewers need, and it was the biggest gap against the portfolio standards. Today only allowlisted Google accounts can reach the app, and the demo opens it to anyone, so the hardening can't wait. The rest of 7.1, 7.2 and accessibility follow once the demo is live. Leaving the tour for later gets the demo out sooner, and gives time to approve the character's lines.

## Keep a daily Neon snapshot with a scheduled GitHub Action (2026-11-09)
**Decision:** a daily GitHub Action replaces the free plan's single Neon snapshot with a fresh one, using a Neon API key scoped to this project and stored as a GitHub secret. Before each release it's also run by hand. It only deletes snapshots it made.
**Why:** Neon's free plan keeps only 6 hours of history, and its one manual snapshot doesn't renew itself, so a problem noticed the next day couldn't be undone. Daily scheduled snapshots and longer history need a paid plan. A daily encrypted export kept in GitHub was turned down: it would put the production database password in GitHub, and this public repo's Action files can be downloaded by any signed-in GitHub user, so it would rely entirely on the encryption. **Gap:** there's only ever one snapshot. A problem that started more than 6 hours ago and is still unnoticed when the next snapshot runs can't be recovered. The runbook's first step, disabling the workflow, protects the good snapshot once a problem is found.

## Check uptime and errors once a day with GitHub Actions, and add no new services (2026-11-05)
**Decision:** a scheduled GitHub Action checks the live site once a day and fails if a page is down or returns a server error; GitHub's failure email is the alert. No uptime service (such as UptimeRobot) or error tracker (such as Sentry) is added, and backups rely on Neon.
**Why:** the app has two regular users, so finding a problem within a day is acceptable, and every extra account is one more thing to secure and maintain. Scheduled jobs are already limited to once a day to save Actions minutes. **Gap:** an outage or error can go unnoticed for up to 24 hours, and errors on pages the check doesn't visit are only seen in Vercel's logs. If that ever matters, UptimeRobot's free plan is the first upgrade. GitHub also turns off scheduled workflows in a public repo after 60 days without activity; turning it back on in the Actions tab restarts it.

## Let the page tell the server what day it is (2026-11-03)
**Decision:** Home and Weigh-ins send the visitor's local date with their stats requests. The server uses it if it's within a day of its own UTC date, and otherwise uses its own.
**Why:** "today" depends on where the visitor is, and the server runs in UTC. Storing each user's time zone would need a setting and a migration, and would still be wrong while travelling. The page already knows the right date. A visitor could only change their own stats with it, and the one-day window keeps it to a date that really is "today" somewhere.

## Check the performance budget in the browser tests, not Lighthouse (2026-11-02)
**Decision:** measure page weight, request count and Largest Contentful Paint with Playwright, inside the existing browser test suite, under an emulated 4G connection.
**Why:** the app's pages need a signed-in user. The browser tests already sign in with a test cookie, while Lighthouse CI would need a separate sign-in workaround and another tool to maintain. Sizes and request counts don't vary between runs. Load speed under a slowed network depends mainly on page weight and round trips, not on how fast the CI machine is, and it was stable across five local runs. A Lighthouse performance score isn't checked; that's a known gap, acceptable while sizes and Largest Contentful Paint are guarded.

## Reset coverage to the honest number after formatting (2026-11-02)
**Decision:** lower the page-code coverage baseline from 84.5% to 75.4%, and say why, rather than exclude code or adjust the measure to keep the higher figure.
**Why:** compressed JavaScript let one test mark a whole long line as covered. Formatting put statements on their own lines, so the new number shows what the tests really run. The tests themselves didn't change.

## Gate production deploys with Vercel Deployment Checks and branch protection (2026-11-01)
**Decision:** `main` accepts changes only through pull requests that pass the tests, including from admins, and Vercel holds each production deploy until the `test` check passes on `main`.
**Why:** a failed test had gone live during the 4.1.0 release. This needed less setup than having GitHub Actions deploy, and the two layers cover different failures: one stops bad code merging, and the other stops anything that fails only after merging. The docs say CI/CD now because all of this was proven with deliberate failures.

## Track user flow coverage alongside code coverage (2026-11-01)
**Decision:** keep a list of every user flow, linked to the tests that prove it on each device, and report it on every run.
**Why:** code coverage shows which lines ran, not whether a user's goal works. It can look excellent while a whole flow or device goes untested, as phone sizes did here.

## Keep the repo public, under the MIT license (2026-10-31)
**Decision:** the code stays public and open source.
**Why:** this project is a portfolio showcase, so reviewers should be able to see the code, tests, CI and requirements, not just the finished site. Real data isn't in the repo, so being public doesn't expose it.

## Demo visitors will get their own separate database (2026-10-31, planned)
**Decision:** public demo accounts will live in a separate, empty database, not alongside real accounts.
**Why:** even if a per-user check had a bug, a public visitor could only ever reach other temporary demo accounts. Keeping them in the production database was simpler but relied entirely on those checks.

## Each demo visitor gets a private, temporary account (2026-10-31, planned)
**Decision:** one click creates a fresh account full of mock data, wiped when the visitor leaves or logs out.
**Why:** a shared account would show visitors each other's edits, and a read-only one would stop them trying the best part of the app.

## Requirements are written for new work only (2026-10-31)
**Decision:** requirements live in the repo from now on, starting with upcoming work. Past work isn't back-written.
**Why:** requirements written after the fact wouldn't reflect how the work was really done. The changelog and this log cover the history.

## Hide the health bar until it's redesigned (2026-10-30)
**Decision:** the health bar and its settings are hidden for everyone, with the code kept.
**Why:** its position and size didn't hold up across screen widths: it could cover the weight plates or shrink until unreadable. New art wouldn't fix that, so it needs a proper redesign or removal.

## Use a Neon branch as the database sandbox (2026-10-31)
**Decision:** local development and `dev` previews use a Neon branch, with a badge showing which database is in use.
**Why:** both used to share the production database. A branch is a full, resettable copy that's created instantly, and it gives a realistic place to test. Neon's automatic per-preview branches were turned down in favor of one predictable sandbox.

## Call it CI, not CI/CD, until deploys wait for tests (2026-10-30)
**Decision:** public docs described a CI pipeline only until deploys were gated, which happened on 2026-11-01.
**Why:** Vercel was deploying `main` whether or not tests passed, so "CI/CD" wouldn't have been accurate.

## Keep server-rendered pages, and swap them in place (2026-10-28)
**Decision:** the header, footer and menus load once and nav clicks swap in only what changes, while the server still renders complete pages. Any unexpected response falls back to a normal page load.
**Why:** every nav click was a full reload, which made Windows flash its white cursor over the custom one and rebuilt an unchanging shell. A full front-end framework rewrite wasn't needed, and this keeps refreshes, bookmarks and direct links working.

## Build the test safety net before the migration (2026-10-28)
**Decision:** the browser tests and coverage tracking came first, then the navigation work.
**Why:** the migration was almost entirely page code, and nothing tested that yet. Doing it in this order gave the riskiest change a safety net, and the tests found real bugs along the way.

## Use Playwright for browser tests, and measure JavaScript coverage (2026-10-28)
**Decision:** Playwright with pytest, using Chromium's built-in coverage for page code.
**Why:** it plugs into the existing test runner, waits for elements automatically, records traces on failure and needs no build step for coverage. Selenium needs more glue, and Cypress would have meant a second, JavaScript-only test stack.

## Guard coverage with a ratchet, not a fixed target (2026-10-28)
**Decision:** CI fails if coverage drops more than 0.5 points below a recorded baseline.
**Why:** it stops quality slipping without encouraging tests written just to hit a number.

## Move from SQLite to Postgres on Neon (2026-07-17)
**Decision:** replace the local SQLite file with hosted Postgres.
**Why:** SQLite served the early local-only app well, but Vercel's serverless hosting has no persistent disk to keep a database file on. Neon offers serverless Postgres with a free tier and a Vercel integration.
