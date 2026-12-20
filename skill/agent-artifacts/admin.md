# agent-artifacts: admin key

For keys where `artifacts_cli.py me` says `"admin": true`. `artifacts_cli.py`
is the same command as in [SKILL.md](SKILL.md). Do what the user asks, and
confirm with them before removing a person: their key stops working and their
files are deleted at once.

```bash
artifacts_cli.py users                   # everyone: used_bytes, files, quota_bytes, own_quota, last_upload_at
artifacts_cli.py stats                   # users, files, used_bytes, disk_free_bytes
artifacts_cli.py settings                # user_quota_bytes, max_total_bytes, ttl_seconds
artifacts_cli.py settings ttl-hours 24        # keep new uploads 24 hours (1 to 720)
artifacts_cli.py settings user-quota-mb 500   # everyone's space
artifacts_cli.py settings max-total-mb 5120   # all files together
artifacts_cli.py invite petrov           # a one-time link for petrov, valid 7 days
artifacts_cli.py invite petrov 14        # ... valid 14 days (1 to 30)
artifacts_cli.py invites                 # open invites, with their ids
artifacts_cli.py cancel-invite <id>      # cancel one
artifacts_cli.py quota petrov 1000       # petrov's own quota in MB
artifacts_cli.py quota petrov null       # back to the common quota
artifacts_cli.py remove petrov           # revoke the key, delete the files; not with files in Google Drive
```

You give MB, hours and days; answers come in bytes and seconds, as the
service sends them. Show sizes to the user in MB and times in hours. Sizes are
at least 1 MB, times at least an hour. A new lifetime applies to uploads from
then on: files already stored keep their expiry. `max-total-mb` cannot exceed
what the disk can hold, and the error says how much it can. The lifetime, the
quotas and the total limit are only for files on the server's disk: files in
Google Drive have none of them, and `used_bytes` in `users` and `stats` leaves
them out, while `files` counts them.

**Invites.** `artifacts_cli.py invite` prints JSON with `url`. Give that link
to the user to pass on. It is shown only now: the service keeps only its hash.

The name becomes the person's name: letters, digits, `.`, `_`, `-`, not
starting with a dot. `409 name_taken` means the name already has a key or an
open invite. The person opens the link, presses a button and gets their key
once, with a text to paste into their own agent.

An admin cannot remove its own key.
