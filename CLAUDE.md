# Repository rules

- **Subscription addresses stay current.** Any change that adds, renames or
  removes a public feed in `docs/` must update the "Subscribe" table in
  `README.md` in the same change.
- List only the stable `-current.ics` addresses
  (`https://apo-chronos.github.io/calendars/<feed-dir>/<name>-current.ics`).
  Never list the dated per-iteration snapshots.
- `tests/test_readme_subscriptions.py` checks both; run `pytest` before
  committing.
- Documentation updates go on their own branch and reach `main` by pull request.
