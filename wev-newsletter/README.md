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

Drafts and `review.md` (every profile found) are written to `drafts/<slug>/`.
Check it before posting. Drafting a new issue counts the previous one's tags as
posted. LinkedIn and Facebook only tag a name picked from their dropdown.

The `social_handles` table is defined in `supabase/migrations/`.
