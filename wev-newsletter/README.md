# wev-newsletter

Drafts the Instagram, LinkedIn and Facebook posts for a newsletter issue.
It uses the scraper's virtualenv, `.env` keys (Tavily, Gemini) and database helpers.

Run from the repo root:

```bash
# draft (profiles found are kept in the main local database)
wev-scraper/venv/bin/python wev-newsletter/newsletter_social.py <post link>

# correct a profile
wev-scraper/venv/bin/python wev-newsletter/newsletter_social.py --set "Name" instagram=@handle

# tests
wev-scraper/venv/bin/python -m pytest wev-newsletter
```

Drafts and `review.md` (every profile found) are written to `drafts/<slug>/`,
always as one complete set. Check it before posting. Each run counts the
profiles tagged in earlier issues' drafts as posted, so they give way first
when there are too many mentions; counting again changes nothing, so the
database catches up after a restore. LinkedIn and Facebook only tag a name
picked from their dropdown.

A saved profile records who it was checked for. If `review.md` says a profile
is "not used, saved for … not this one" (same short name, different
organization or website),
run again with `--refresh "Name"` to search for this one, or give the right
profile with `--set`; a profile set by hand is used for whoever has the name,
while the row's searched profiles stay with the subject they were found for.
`--refresh` also clears the warning after two organizations were merged into
one. Two subjects with the same short name in one issue share one row, so neither
uses the searched profiles, even after `--refresh`; a profile given with
`--set` is used for both.
A `--set` made while a draft is searching is kept.

The `social_handles` table is defined in `supabase/migrations/`.
