# Evaluation results

Model `nvidia/nemotron-3-ultra-550b-a55b:free` · 2026-11-29 · 38 questions · max 3 repair attempts

| Metric | Value |
|---|---|
| Execution accuracy | **33/38 (87%)**, 95% CI 73%-94% |
| Accuracy without the repair loop (first attempt only) | 33/38 (87%) |
| Questions rescued by repair | 0 |
| SQL executed without error | 38/38 (100%) |
| Wrong results (ran, but differ from gold) | 5 (extra column: 4, missing column: 1) |
| Not scored (LLM or system error) | 0 |
| Latency, SQL pipeline only | mean 6.1s, median 5.5s, p95 11.5s |

Execution accuracy compares result rows with the gold query's rows (see `evaluate.py`).

| difficulty | questions | executed | correct | mean latency |
|---|---|---|---|---|
| easy | 10 | 10/10 | 7/10 | 5.4s |
| hard | 15 | 15/15 | 13/15 | 6.5s |
| medium | 13 | 13/13 | 13/13 | 6.1s |

| category | questions | executed | correct | mean latency |
|---|---|---|---|---|
| aggregation | 9 | 9/9 | 8/9 | 5.1s |
| basic | 10 | 10/10 | 7/10 | 5.4s |
| complex | 9 | 9/9 | 8/9 | 7.5s |
| relational | 10 | 10/10 | 10/10 | 6.3s |

## Questions not answered correctly

| Question | Status | Generated SQL or error |
|---|---|---|
| Which movie has the longest runtime? | wrong_result (extra column) | `SELECT title, runtime FROM movies WHERE runtime = (SELECT max(runtime) FROM movies)` |
| Which movie has the shortest runtime? | wrong_result (extra column) | `SELECT title, runtime FROM movies ORDER BY runtime ASC LIMIT 1` |
| Which movies were released before 1980? | wrong_result (extra column) | `SELECT title, release_year FROM movies WHERE release_year < 1980 ORDER BY release_year` |
| Which genre has the most movies? | wrong_result (missing column) | `SELECT g.name FROM genres g JOIN movie_genres mg ON g.genre_id = mg.genre_id GROUP BY g.name ORDER BY COUNT(*) DESC LIMI` |
| Which Christopher Nolan movies have a rating above 8.5? | wrong_result (extra column) | `WITH avg_ratings AS (     SELECT movie_id, AVG(rating) AS avg_rating     FROM ratings     GROUP BY movie_id     HAVING A` |
