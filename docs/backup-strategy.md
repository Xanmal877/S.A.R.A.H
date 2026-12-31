# Backups

## What a backup holds

- Everything under `<root>/state/`: goals, proposals, journal, identity, mood, conversations, profiles, episodes, facts.
- `operator_stop.json` and `hive_config.json`.
- `MANIFEST.json`, with the size and SHA-256 hash of every file.

`<root>` is `~/.sarah`, or `SARAH_STATE_DIR` when it is set.

## What it leaves out

- Secrets: `hive_secret`, `hive_key.pem`, `hive_cert.pem`.
- The browser profile.
- Transient files: the heartbeat, the PID file, watch snapshots, lock and temporary files.
- Symbolic links.
- Everything else outside `state/`, including earlier backups.

A backup is not encrypted. It holds private memories. Keep it somewhere private.

## Automatic backups

The daemon makes one backup a day in `<root>/backups/<UTC time>-auto/`.
The first try is 10 minutes after it starts. An operator stop pauses it.
Each one is checked against its hashes and passes the restore drill, or it is not good.
The first failed one is kept with a `FAILED.txt`. The next good one removes it.

It keeps the newest 7 good ones and the newest one of each of the 4 weeks before.
Your own backups are never deleted.
It does not start with less than 2 GB free, or less than three times the last backup.

    python sarah_ctl.py status                      # backup: good, 5 h old (7 kept)
    python sarah_ctl.py backups                     # every backup: date, size, kind, good or failed
    python sarah_ctl.py backup-copy /mnt/other/sarah
    python sarah_ctl.py backup-copy --off
    python sarah_ctl.py auto-backup off             # default: on

`backup-copy` sets an existing folder on another disk (`--same-disk` allows the same one).
Every good automatic backup is copied there and its hashes are checked.
The same keep rule applies to the automatic copies in that folder. Nothing else in it is deleted.
A missing disk shows in `status` and does not fail the backup. Nothing goes over the network.
Restoring stays by hand, with the daemon stopped.

## Keep a second copy

Backups under `<root>/backups` sit on the same disk as the state.
If that disk dies, you lose both.
Make a second copy on another disk:

    python sarah_ctl.py backup --to /mnt/other-disk/sarah-2027-01-01

The directory must be new or empty. `prune-backups` never removes a `--to` copy.

## Routine

    python sarah_ctl.py backup
    python sarah_ctl.py verify-backup ~/.sarah/backups/<time> --drill
    python sarah_ctl.py prune-backups --keep 14

Prune only after the drill passes.

A backup that fails removes what it wrote.
A killed process or a power cut can still leave a partial folder.
That folder has no `MANIFEST.json`. Delete it by hand.
An automatic run cleans up after itself: its half folder ends in `-auto.partial`, and the next run removes it.

## Example timer

This is an example only. Nothing installs it. You decide whether to use it.
Change the paths to your checkout and your Python.

`~/.config/systemd/user/sarah-backup.service`:

    [Unit]
    Description=Back up Sarah, drill the backup, prune old ones

    [Service]
    Type=oneshot
    WorkingDirectory=%h/S.A.R.A.H
    ExecStart=%h/S.A.R.A.H/venv/bin/python sarah_ctl.py backup
    ExecStart=/bin/sh -ec 'newest=$$(ls -d %h/.sarah/backups/20*Z | tail -n 1); %h/S.A.R.A.H/venv/bin/python sarah_ctl.py verify-backup "$$newest" --drill'
    ExecStart=%h/S.A.R.A.H/venv/bin/python sarah_ctl.py prune-backups --keep 14

`~/.config/systemd/user/sarah-backup.timer`:

    [Unit]
    Description=Daily Sarah backup

    [Timer]
    OnCalendar=daily
    Persistent=true

    [Install]
    WantedBy=timers.target

A failed step stops the later ones, so a failed drill prunes nothing.
If you use `SARAH_STATE_DIR`, set it in the service and change the backup path.

## Restore

1. Stop the daemon. Restore refuses while it runs.
2. Check the backup: `python sarah_ctl.py verify-backup DIR --drill`
3. Restore it: `python sarah_ctl.py restore DIR --yes`
4. Start the daemon.

The old state is not deleted. It moves to `<root>/state.before-restore-<time>`.
`operator_stop.json` and `hive_config.json` are moved aside the same way when the backup holds them.
Secrets and the browser profile are not touched.
A restore brings back anything you forgot after the backup was made.

## What the drill proves

- Every file matches the manifest, and every SQLite file passes `integrity_check`.
- The files can be copied into a fresh private state root.
- The stores in the report load there with Sarah's own loaders. The counts show what came back.
- No load hit an unreadable file or an unknown version, or set a file aside.

The scratch copy is `<root>/backups/.drill-<time>`. The drill removes it.
If the process is killed, delete that folder by hand.
The drill does not change the live state.

## What the drill does not prove

- That the counts are what you expect. Read them. An empty or missing store passes with 0.
- That the content is correct or current.
- That `operator_stop.json`, `hive_config.json` or files not named in the report can be loaded.
- That every field of every record is valid.
- That the daemon starts, or that a restore onto this machine succeeds.
- That secrets, the browser profile or your models can be recovered.
- That the backup will survive a disk failure.
