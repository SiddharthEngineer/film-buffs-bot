# Film Buffs service account migration

Schedule a maintenance window with the VPS administrator. The current service runs as `dev`. The new unit uses the dedicated `film-buffs-bot` system account, hides home directories, and permits writes under the existing data and backup directories. The account needs no SSH keys, password, sudo, deploy group membership, or agent credentials.

## Before stopping the service

1. Review the application commit and the proposed unit. Run the application tests on the coding checkout.
2. Check the installed unit and drop-ins. Keep an administrator-only copy of the active unit and any drop-ins for rollback. Review the sudo rules for `dev` and remove any permission to install or edit the unit as part of routine deploys. Preserve only the restart access the administrator intends to delegate.
3. Create a system user and group named `film-buffs-bot` with a nologin shell and no home directory. Check for an existing account before creating one.
4. Verify the service identity can traverse the live checkout and read the code, configuration layout and virtual environment. Check where `.venv/bin/python` resolves. Use a system interpreter outside home directories, since the service cannot access home directories. Verify the service account cannot write the source checkout or virtual environment.

## Cutover

1. Stage the reviewed code in the live checkout and sync the locked dependencies during the maintenance window. Stop the service and close any maintenance scripts that have the live database open before changing ownership. Save a private, consistent SQLite backup using SQLite's backup API. Preserve the existing database through the migration. Check the backup can pass SQLite integrity checks.
2. Give the service user ownership of `/srv/film-buffs-bot/.env` and mode `0600`. Set `data/` and `backups/` and their contents to the dedicated user and group. Set directories to `0700` and regular files to `0600`, including existing DB copies, sidecars and exports. Review inherited ACLs and verify that unrelated users cannot read them.
3. Have the administrator install the separately reviewed unit as root, run `systemd-analyze verify /etc/systemd/system/film-buffs-bot.service`, reload systemd, and start the service. Review any existing drop-ins for settings that override the new restrictions.
4. Check the unit is active and runs as the dedicated user. Verify Discord connects, the database opens, and a backup can be written. Review journald for errors without copying secrets. Run owner-approved live maintenance tools from the live checkout as the dedicated service user. Routine code deploys can still run as the deployment account with scoped restart authorization.

## Rollback

Stop the service and investigate any startup error first. The administrator can restore the prior unit and its previous file access permissions from the recorded state. Keep the current database if it passes integrity checks. Restore the private pre-migration backup only if data recovery requires it. Reload systemd, restart, and repeat the health checks. Keep rollback copies private.
