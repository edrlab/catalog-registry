-- Local and CI only. The migrations run `CREATE EXTENSION IF NOT EXISTS` for each of these
-- (`847ef861dbdb` unaccent and pg_trgm, `d4b8e2f61a90` tin, `b8d4f02a6c31` postgis), so a deployed database gets them from
-- `alembic upgrade head`, provided the migration user may create them. They are created here as well
-- so a local database has them before any migration runs. Nothing else: a local database should not
-- have an extension the deployed one lacks.
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS tin;
CREATE EXTENSION IF NOT EXISTS postgis;
