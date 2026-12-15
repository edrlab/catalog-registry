# The database for local development and tests: Lead (TIN's open-source stand-in) plus PostGIS,
# which the deployed database has. Not for production.
#
# The Lead image ships PostgreSQL 18.6, and every PostGIS 3.7 build in the PostgreSQL apt
# repository needs a symbol added in 18.7 (`heap_datum_check`), so the server moves to 18.7 too:
# the deployed database's version. Lead's TIN extension loads on it unchanged.
#
# shortcut: the apt repository keeps only recent builds, so these pins stop resolving when it moves
# on. When the build fails, pin the current candidates (`apt-cache policy postgresql-18
# postgresql-18-postgis-3`), or move the base image to a Lead release built on 18.7.
FROM planetscale/lead:pg18@sha256:ebb795acccd7f7bdabc009ca9490b73c4dbb216f61bc4ebcc4d95e284cc96b76

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      postgresql-18=18.7-1.pgdg13+5 \
      postgresql-client-18=18.7-1.pgdg13+5 \
      postgresql-18-postgis-3=3.7.0+dfsg-3.pgdg13+1 \
      postgresql-18-postgis-3-scripts=3.7.0+dfsg-3.pgdg13+1 \
 && rm -rf /var/lib/apt/lists/*
