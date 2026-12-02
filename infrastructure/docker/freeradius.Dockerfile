FROM freeradius/freeradius-server:latest-3.2-alpine

# Install libpq so FreeRADIUS's rlm_sql_postgresql driver links cleanly at startup.
RUN apk add --no-cache libpq
