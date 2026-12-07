-- Runs only when the optional Compose database volume is first initialized.
-- The application owns its database but cannot create roles or other databases.
\getenv app_password POSTGRES_PASSWORD
SELECT format('CREATE ROLE raypage LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD %L', :'app_password') \gexec
ALTER DATABASE raypage OWNER TO raypage;
\connect raypage
ALTER SCHEMA public OWNER TO raypage;
-- Administration uses the local container socket; no administrator password is
-- shared with the application or usable over the Compose network.
ALTER ROLE postgres PASSWORD NULL;
