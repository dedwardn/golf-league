# Runbook

The league runs as one Fly.io machine in Stockholm, the app `wintertour`, with the database file on one Fly volume (D20). Players' links read `https://wintertour.fly.dev/k/<token>`. Every command below runs from the repository root on the owner's Mac.

## Settings

| Variable | Where it is set | What it is |
|---|---|---|
| `LEAGUE_DATABASE` | `fly.toml` | The database file, `/data/league.db`, on the volume. |
| `LEAGUE_SEASON` | `fly.toml` | The season the app serves, `Winter Tour 26/27`. A new season is a new value and a deploy. |
| `LEAGUE_ADMIN_TOKEN` | Fly secret | A long random secret. The admin link is `https://wintertour.fly.dev/admin/k/<token>`. Never in `fly.toml` or the repository. |

Changing `LEAGUE_ADMIN_TOKEN` replaces the admin link: the old link and every admin cookie stop at once (D19).

```bash
fly secrets set --app wintertour LEAGUE_ADMIN_TOKEN=<new token>
```

Setting a secret restarts the machine. Keep the token in a password manager; Fly shows only its digest. Opening the new link signs the admin in again.

## First deploy

```bash
brew install flyctl
fly auth login
fly apps create wintertour
fly volumes create league_data --app wintertour --region arn --size 1 --snapshot-retention 30
openssl rand -hex 32
fly secrets set --app wintertour LEAGUE_ADMIN_TOKEN=<the token printed above>
fly deploy
fly scale count 1 --app wintertour
```

The app migrates the empty database when it starts. Open the admin link, then pull a checked copy (below) once, so the backup path has worked before the season depends on it.

## A new version

```bash
fly deploy
```

Migrations run when the app starts. Before a deploy that changes the schema, pull a checked copy first.

## Logs

```bash
fly logs --app wintertour
```

## Backups

Fly snapshots the volume every day and keeps 30 days, stored apart from the machine. A lost volume restored from a snapshot loses what was written since that snapshot, at most about a day of cards.

Because the snapshots live with Fly, **closing a round ends with pulling a checked copy to the Mac**, so a copy off Fly exists after every closed round.

## Pull a checked copy

The copy is made with SQLite's backup API, so it is consistent while the app runs.

```bash
fly ssh console --app wintertour -C "python3 -c \"import sqlite3; sqlite3.connect('/data/league.db').backup(sqlite3.connect('/data/copy.db'))\""
```

```bash
mkdir -p ~/league-backups
```

```bash
fly ssh sftp get --app wintertour /data/copy.db ~/league-backups/wintertour-$(date +%F).db
```

```bash
sqlite3 ~/league-backups/wintertour-$(date +%F).db "PRAGMA integrity_check"
```

The check reads `ok`. Anything else: pull again before trusting the copy.

## Restore from a snapshot

```bash
fly volumes list --app wintertour
fly volumes snapshots list <volume id>
fly volumes create league_data --app wintertour --region arn --size 1 --snapshot-retention 30 --snapshot-id <snapshot id>
fly machine list --app wintertour
fly machine destroy <machine id> --app wintertour --force
fly volumes destroy <old volume id> --app wintertour
fly deploy
```

The deploy starts a machine on the restored volume. If the newest copy on the Mac is newer than the snapshot, restore that instead.

## Restore from a copy on the Mac

```bash
fly ssh sftp shell --app wintertour
```

In that shell, `put ~/league-backups/<file>.db /data/restore.db`, then leave it. Then copy it into the database with SQLite's backup API, as the pull does the other way. The copy takes the database's lock as the app's own writes do, so the running app never writes into a half restored file. Then restart, so the app migrates the copy if it is older than the running version:

```bash
fly ssh console --app wintertour -C "python3 -c \"import sqlite3; sqlite3.connect('/data/restore.db').backup(sqlite3.connect('/data/league.db'))\""
fly apps restart wintertour
```
