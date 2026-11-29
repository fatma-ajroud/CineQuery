# Database

PostgreSQL, 8 tables: 50 movies (1972-2023), 29 directors, 121 actors, 15 genres, 50 ratings.

| Table | Contents |
|---|---|
| `movies` | title, release_year, runtime (minutes), language |
| `directors`, `actors`, `genres` | names |
| `ratings` | one rating per movie (0-10) |
| `movie_directors`, `movie_actors`, `movie_genres` | many-to-many links (`movie_actors` also has `role`) |

```
directors ──< movie_directors >── movies ──< ratings
actors    ──< movie_actors    >──────┤
genres    ──< movie_genres    >──────┘
```

`schema.sql` and `seed.sql` run automatically, in that order, the first time the container starts
(`docker compose up -d db`). To reload them manually:

```bash
docker compose exec -T db psql -U movies -d moviesdb < database/schema.sql
docker compose exec -T db psql -U movies -d moviesdb < database/seed.sql
```

To start from scratch: `docker compose down -v && docker compose up -d db`.
