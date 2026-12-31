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

## Moving her to another installation

A snapshot is not a backup. It is one file of who she is, for a clean installation:

    python sarah_ctl.py snapshot export ~/sarah.tar [--without memories,people,home]
    python sarah_ctl.py snapshot show ~/sarah.tar
    python sarah_ctl.py snapshot import ~/sarah.tar          # daemon stopped

In it: identity, personality with its history, mood, opinions, profiles, facts, episodes, saved notes,
journal, lessons, goals, inbox and her simulated home. Local-only marks stay. Keys, model, screen and
shared folder settings, usage, conversations, proposals, approvals, the audit log and backups are not;
`show` lists what a snapshot leaves out. `--without people` leaves out profiles, relationship notes, and the
facts, episodes, goals and inbox items of anyone but you; the journal is not filtered.

The file is a tar of plain text (format 2): one JSON file per store, facts and episodes as JSON lines,
`schema/` with one JSON Schema per part and a `README.txt`. No database is inside. Import checks each file
against the schemas in `modules/snapshot/schemas/`, never against the ones in the file, and builds new
databases from the rows. A field no schema knows is refused, at export too: a store that gains a field
needs it in its schema. The talk passages that episodes point to travel as `passages.jsonl`, checked against their sha256;
links to talks, proposals and archive messages survive, links to files do not. Proposals themselves stay
behind, so such a passage reads as gone elsewhere. A file that holds a passage is refused by versions
from before #157. A format 1 file is still imported; export writes only format 2. Export, import
into a clean installation and export again gives the same file apart from its time and the seal over it;
an unpaused goal of her own also differs, because it arrives paused.

The file is not encrypted and holds private memories. It is written 0600 and never over an existing file.
Import checks it with her own loaders, then puts `state/` in place in one step. Her own goals arrive
paused. Where she already has data, `--replace` first makes a checked backup
(`backups/<time>-before-import`) and moves the old folder to `state.before-import-<time>`; everything
in the old `state/` goes with it, conversations and proposals too. After a power cut during an import,
a `.import-<time>` folder may remain in the state root; if its `state/` holds your old data, keep it.

## Upgrades

`state/written_by.json` says which commit last prepared the state.
When a daemon start finds another commit or other store versions, it first makes one checked backup,
`<root>/backups/<UTC time>-before-upgrade/`, and only then writes anything.
The newest 5 are kept; an older one goes only after a newer one was made and checked. `prune-backups` leaves them alone.
It is made once per upgrade, and not for an empty state.
If it cannot be made, the daemon does not start and says why.

    python sarah_ctl.py upgrade --check     # read-only: stores, versions, what will be added, problems

A state written by a newer version is refused and left untouched: run the newer code, or go back.
Only the daemon start makes this backup. Commands that change state, run with new code before the
first start, change it without one. Run `upgrade --check` and the daemon first.

## Going back

Do the restore with the newer code, then check out the older one. Older releases may have no
`restore`, or not know every file in the backup.

1. Stop the daemon: `systemctl --user stop sarah`
2. Find the backup: `python sarah_ctl.py backups`
3. Check it: `python sarah_ctl.py verify-backup ~/.sarah/backups/<time>-before-upgrade`
4. Restore it: `python sarah_ctl.py restore ~/.sarah/backups/<time>-before-upgrade --yes`
5. Check out the version you ran before: `git checkout <commit>`
6. Start the daemon: `systemctl --user start sarah`

What she learned after the upgrade is not in the restored state. It is in `state.before-restore-<time>`.
`auto_backup.json`, `held_notifications.json`, `screen_exclusions.json` and `shared_folders.json`
are not in backups, so a restore leaves them as they are.
If you go back without restoring, delete `state/written_by.json` before you upgrade again,
or no new backup is made.

Releases from before this rule do not read `written_by.json` and do not refuse a newer state.
Measured with 2376783: goals, proposals, identity and conversations refuse a higher version;
the journal and profiles read as empty and refuse writes; the mental state drops fields it does
not know at its next save. So restore before you start an older release.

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
