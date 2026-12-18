# The local gateway

The gateway sits between Claude Code and the providers you connect. One
process serves your sessions. It starts when you launch a session and
can keep running after you exit. You don't need to install a service.

On the card, press **h** for Doctor, then **g** for gateway status and
controls. Or use a separate terminal:

```console
$ charmer gateway status
state: stopped
endpoint: http://127.0.0.1:18317
served: 0
```

**Stopped** is normal before the first launch. When running, the report
includes a process ID and version. `served` counts the names available
at the gateway, not distinct models or provider accounts. One model can
have several names for different efforts. If a restart is due, look for
`restart_pending` and its reason.

## Start, stop or restart

| Command | When to use it |
|---|---|
| `charmer gateway start` | Start now, or check that the current gateway answers |
| `charmer gateway stop` | Stop between turns; a later session request can start it again |
| `charmer gateway restart` | Load the installed version and current settings |
| `charmer gateway restart --new-token` | Replace the local gateway token as well |

**Wait for turns to finish first.** Stopping or restarting interrupts
requests in progress. If sessions are running, charmer asks before
interrupting them. A token replacement invalidates the previous token
immediately. A session still using it may need to be resumed.

After a [charmer update](update.md), the running gateway does not switch
versions on its own. Restart it between turns, then check status again.
For a gateway left running by 2.6.1, see [switching gateways](update.md#switching-gateways).

The gateway normally reloads provider, key and model edits without a
restart. If it doesn't pick up a change, run `charmer doctor`. If it
keeps exiting, read the log before trying again. After three automatic
starts within ten minutes, use `charmer gateway start` yourself.

## Port and proxy

The gateway listens on `127.0.0.1`, not on your network interfaces. A
fresh installation chooses the first free port from 18317 to 18336 once
and saves it. If another program later takes that port, charmer stops
rather than sending its token to that program.

Press **o** on the card to choose a different **Gateway port** (1024 to
65535). To send provider traffic through a proxy, set **Proxy** to a
URL such as `http://localhost:8080`. The schemes `http`, `https`,
`socks5` and `socks5h` are supported. Include the port, not a username,
password or path. The gateway doesn't inherit your shell's proxy settings.

Save with **Ctrl-S**, restart the gateway, then resume sessions that
still point at the old port. Keep localhost out of any system proxy.

## Logs

`charmer gateway logs` shows the last 50 lines; `charmer gateway logs -n 20`
shows the last 20. **Show log** in the gateway dialog shows up to 100.
No output can mean the gateway hasn't started yet.

The on-demand process writes to
`~/.local/state/charmer/gateway/gateway.log`. At startup, a log larger
than 8 MiB becomes `gateway.log.1`. The command masks known key values
and common token patterns, but messages can still include email addresses,
account file names and provider errors. Don't post raw logs.

## Optional: run under a service manager

`charmer gateway run` runs in the foreground. Its output goes to the
service manager, not the on-demand log. Use one supervisor only. Finish
setup and stop any running gateway before starting the service. Use your
manager to stop or restart a supervised gateway, including after updates.
Otherwise the manager and charmer can both try to start it.

### Linux with systemd

Example user unit, `~/.config/systemd/user/charmer-local.service`:

```ini
[Unit]
Description=Local gateway for charmer

[Service]
ExecStart=%h/.local/bin/charmer gateway run
Restart=on-failure
RestartSec=5
UMask=0077

[Install]
WantedBy=default.target
```

Use your systemd user manager to reload units, enable this unit and
start it. Give it a different name from the old charmer 2 service.

### macOS with launchd

Example `~/Library/LaunchAgents/local.charmer.gateway.plist`. Replace
`/Users/you` with your absolute home path. launchd doesn't expand `~`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
  <key>Label</key><string>local.charmer.gateway</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/you/.local/bin/charmer</string>
    <string>gateway</string>
    <string>run</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
</dict>
</plist>
```

Load it as a user agent, not a system daemon. Unload your service before
uninstalling charmer or going back to 2.6.1.
