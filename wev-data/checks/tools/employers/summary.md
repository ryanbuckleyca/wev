# Employer check

Made by `wev-scraper/scripts/check_employers.py`.

16 employers re-assessed with the current code (flash, falling back to flash-lite,
as in production). Nothing here was saved to the database.

## How often the new answer is right (employers you've reviewed)

| Field            | ok  | wrong | unsure | right |
| ---------------- | --- | ----- | ------ | ----- |
| name             | 14  | 1     | 0      | 93%   |
| social economy   | 16  | 0     | 0      | 100%  |
| governance       | 12  | 1     | 3      | 92%   |
| sector           | 12  | 4     | 0      | 75%   |
| description (en) | 3   | 13    | 0      | 19%   |
| description (fr) | 4   | 12    | 0      | 25%   |
| mission (en)     | 12  | 4     | 0      | 75%   |
| mission (fr)     | 9   | 7     | 0      | 56%   |
| values found     | 12  | 4     | 0      | 75%   |
| work values      | 9   | 4     | 3      | 69%   |

16 employers reviewed. Small samples: read each share as ±20–30 points.

## Names the model would give differently

| Stored                                                     | New answer                        |
| ---------------------------------------------------------- | --------------------------------- |
| Le Groupe Alpha Laval                                      | Groupe Alpha Laval                |
| Intellectual Disabilities (North & West Vancouver) Society | Intellectual Disabilities Society |
