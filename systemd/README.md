# systemd user timer

`google-meet-2.timer` periodically runs `google-meet-2.service`; the service executes `hermes meet invites sync` under the systemd user account. It can start approved invitations, so inspect the invite queue and consent state before enabling it. The unit files are examples, not automatically installed or enabled.

Install for the current user and inspect the resolved executable before activation:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/google-meet-2.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user cat google-meet-2.service
```

The supplied unit uses `%h/.local/bin/hermes` and the default Hermes home. For a different executable or profile, customize the copied unit, not the repository file. For example, create a drop-in with `systemctl --user edit google-meet-2.service` and set both the executable and profile explicitly:

```ini
[Service]
ExecStart=
ExecStart=/absolute/path/to/hermes meet invites sync
Environment=HERMES_HOME=/absolute/path/to/profile-home
```

Use the same `HERMES_HOME` and Hermes executable that own the invites. Confirm the paths and profile first; a wrong profile can process a different queue. Then enable only after review:

```bash
systemctl --user daemon-reload
systemctl --user enable --now google-meet-2.timer
systemctl --user list-timers google-meet-2.timer
systemctl --user disable --now google-meet-2.timer
```

The timer starts 15 seconds after activation and repeats 60 seconds after the service becomes inactive. The service has a 125-minute runtime cap and a restrictive umask (`0077`). User services may stop when the user logs out unless lingering/session policy keeps them available. Disabling the timer prevents future runs; it does not itself end a meeting already started by a prior run. Check service result and meeting status separately; a timer being enabled or a process starting does not prove successful admission.

Do not run this timer against unreviewed invitations or assume its systemd context has the same environment as an interactive shell. Keep OAuth tokens and the Hermes home private. Never modify the shipped unit to bake a user-specific path into the public source.
