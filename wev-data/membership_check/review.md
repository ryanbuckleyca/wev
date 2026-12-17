# Membership check

Built 2026-12-14 from prod (read only). 1736 employers are stored as member-governed non-profits (GOV_4):

- open: 0
- closed: 0
- unconfirmed: 0
- not checked: 1736

```text
A member-governed non-profit is governed by members wider than its board
(Quebec Loi sur l'economie sociale, art. 3). Directors who are the only
members and choose their own successors do not count.

Replace each "?" with:
  open     its own pages show people beyond the board can join and vote
  closed   its own pages say the directors are the only members
  unsure   nothing public either way
and put the page you used after it, e.g. "- open: membership: https://...".
```

Employers not yet checked by the assessor are listed in all.csv; they get a
membership state when they are next assessed.

## Closed membership, still classed as member-governed (0)

The employer's own pages say its directors are its only members, but it is still stored as a GOV_4 subtype (catch-up records membership but does not change governance). Under the Quebec test it is Excluded (non-SSE).

## Membership not confirmed (0)

The assessor found nothing on the employer's own pages showing who its voting members are. Look for a membership page, an AGM notice, or bylaws.
