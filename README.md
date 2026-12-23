# Noticeboard crawler

Reads employers' own job boards and official scholarship pages for
[Noticeboard](https://noticeboard.work), and saves new, changed and closed openings.

- `sources.yaml` lists every page it reads and how often.
- `gradtrakka/fetchers/` has one reader per kind of job board.
- It follows each site's robots.txt, reads one page at a time per site and pauses in between.

If you run one of these sites and want it left out, open an issue.

This is a copy of the code that runs. It is developed elsewhere, so pull requests
aren't merged here.
