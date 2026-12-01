# SystemTest live report server — setup & rebuild

**The report server runs ONLY on the results-DB VM `10.136.218.74` (hostname `u2404-kenmin`), systemd service
`grs-report`, next to PostgreSQL.** `10.136.210.243` is the acheng workstation and is NOT a report server (its boot task
and watchdog are Disabled). Everything about the Windows task, `schtasks`, firewall and `report_server.py
restart/status/install-task` below is the retired workstation setup, kept only for a rebuild of that copy.

Serves the same HTML `report.py` writes to a file, but on demand over HTTP, so
the page always reflects the current DB. **Source + this doc live in this repo
(endpoint-system-test-resource), folder `db/`**, not in claude-resource (a private repo that goes to no VM).

| what | value |
|---|---|
| Server source | `db/system_test_db/report_server.py` (stdlib only, no new deps) |
| Runs on | the results-DB VM `10.136.218.74`, from a **git clone of this repo** at `/home/nsadmin/grs_report_repo` |
| URL | `http://10.136.218.74:8080/report/145` (also `/query`, `/ai_chat`, `/` index, `/healthz`) |
| Data source | PostgreSQL on the same VM, `127.0.0.1` (settings in `/home/nsadmin/grs_report/grs_db.conf`, outside the repo) |
| Auto-start | systemd `grs-report` (enabled at boot, `Restart=always`) |
| Put new code on it | merge to `main` of this repo, then `python db/system_test_db/update_report_vm.py` (git pull on the VM, restart) |
| Check it | `python db/system_test_db/report_servers_status.py` (service active, healthz, VM clone sha = origin/main sha) |
| Old copy | `/home/nsadmin/grs_report` stays as the rollback copy; first unit file saved as `/home/nsadmin/grs-report.service.bak` |

A change to the report, a verdict in `crash_verdicts.json`, a new page: it is done when the cell is read on the LIVE page.

## Operate it with the tools (start here)

```bash
python db/system_test_db/update_report_vm.py          # after ANY change merged to main under db/
python db/system_test_db/report_servers_status.py     # active? is the VM clone at origin/main?
python db/system_test_db/update_report_vm.py --check  # read only: VM sha vs origin/main sha
```
The ssh account is read from REPORT_VM_USER / REPORT_VM_PASS (default account `nsadmin`); no password is stored in this repo.

## The service is active but port 8080 does not answer (firewall on the VM)

Symptom: `report_servers_status.py` shows `URLError` (timeout) for `/healthz` and every page while it also says
`VM service grs-report: active`. ssh (22) still works.

Tell a dead service from a filtered port (all read only):
- From your machine: open a TCP connection to `10.136.218.74:8080`. A timeout (not a refusal) means a firewall drops it.
- On the VM: `systemctl is-active grs-report`; `sudo ss -ltnp` shows `0.0.0.0:8080` owned by python3; a local request to
  `http://127.0.0.1:8080/healthz` (the VM has no curl; use python `urllib`) answers `ok code=...`. Service fine and a remote
  timeout together mean the firewall.
- `sudo iptables -S INPUT` (`-P INPUT DROP`), `sudo ufw status numbered` (no rule for 8080), and the modification time of
  `/etc/ufw/user.rules` say when the rules were rewritten.
- Who is blocked: `sudo journalctl -k --since today -o short-iso`, lines with `UFW BLOCK` and `DPT=8080`; `SRC=` is the
  client's address.

Incident 2026-12-01 (the cause, so the next reader does not search again): at 02:14:57 UTC a login on the VM ran the
Netskope Private Access publisher installer (`bootstrap.sh` from publisher.netskope.com) with sudo. Afterwards ufw was
active with the INPUT policy DROP and only the publisher's own rules (22/tcp, `191.1.1.1` 784/tcp and 785/udp, `tun0` 53
and `169.254.254.100:9090`); `/etc/ufw/*.rules` were rewritten at 02:18 UTC and a `tun0` interface (`191.1.0.1`) appeared.
8080 and 5432 then timed out for every client, so the report pages AND the results-DB ingest (5432) were cut. `grs-report`
itself was healthy the whole time.

What was done (06:19 to 06:38 UTC), after a backup of `/etc/ufw` to `/root/ufw_backup_before_report_fix_20261201`:
```bash
sudo ufw allow from 10.136.0.0/16 to any port 5432 proto tcp     # the DB: same networks as pg_hba.conf
sudo ufw allow from 198.18.0.0/16 to any port 5432 proto tcp
sudo ufw allow 8080/tcp                                          # the report: any source, IPv4 and IPv6
```
Narrower 8080 rules for `10.136.0.0/16`, `198.18.0.0/16`, `100.64.0.0/10` and `10.66.2.0/24` were added first and are now
redundant. 8080 is open to any source because the readers (the team and its managers) come from networks that cannot be
listed; the report server has no password. The database port 5432 stays limited to the two networks above.

If it happens again (the publisher is updated, the VM is rebuilt or hardened): repeat the checks, then the `ufw allow` lines.
Undo: `sudo ufw status numbered`, `sudo ufw delete <n>`; or restore the backup directory and `sudo ufw reload`.
The VM is shared, not dedicated to this service; its owner may harden the firewall again.

## Retired: the workstation copy (do not use)

```bash
python C:/git/claude-resource/grs_tools/system_test_db/report_server.py status
python C:/git/claude-resource/grs_tools/system_test_db/report_server.py restart
python C:/git/claude-resource/grs_tools/system_test_db/report_server.py install-task
```

`status` checks the boot task (state + decoded last result), the watchdog task,
port 8080 listening, `/healthz` on **both** localhost and the LAN address, the
firewall rule, and the DB — exit 0 only when it is really serving to the LAN.
Everything below is the underlying mechanism, kept for a host rebuild; you do not
need to type it during an incident.

**Why the watchdog exists (2026-07-31 → 2026-08-14):** the boot task is
`ONSTART` only. The server process was terminated on 2026-07-31 (`Last Result`
`1073807364`) and, with no re-trigger and nothing probing the port, the dashboard
was dark for two weeks while every other DB check reported healthy. `db_health.py`
now consumes `report_server._status()`, so a dead dashboard alarms with the rest.

The report host and the DB host are **different machines**; Jenkins
(`10.136.208.148`) is a **third**. Nothing here needs to run on Jenkins — the
server only needs to reach the DB and bind a port on the report host.

---

## Prerequisites (already true on the current box)

1. `git clone` claude-resource to `C:\git\claude-resource`.
2. `~/.grs_db.conf` present with `GRS_DB_HOST=10.136.218.74` + `GRS_DB_PASSWORD`
   (see `reference_grs_db_vm.md`). Verify: `python grs_tools/system_test_db/db.py ping`.
3. `pip install psycopg2-binary` (report.py's only real dep).

## Step 1 — smoke-test in the foreground

```bash
python C:/git/claude-resource/grs_tools/system_test_db/report_server.py --host 127.0.0.1 --port 8899
# in another shell:
curl http://127.0.0.1:8899/healthz         # -> ok
curl -s http://127.0.0.1:8899/report/140 | head -c 200
# Ctrl-C to stop.
```

## Step 2 — open the Windows firewall for 8080 (LAN access)

```cmd
netsh advfirewall firewall add rule name="GRS-Report-8080" dir=in action=allow protocol=TCP localport=8080
```
Remove later with:
```cmd
netsh advfirewall firewall delete rule name="GRS-Report-8080"
```

## Step 3 — auto-start at boot (Task Scheduler)

`report_server.py install-task` does both registrations for you (boot task +
watchdog) and warns if the firewall rule is missing — prefer it. The raw commands
below are what it runs, kept so the mechanism is auditable.

Mirror the three DB tasks (same `acheng` account, survives reboot). `pythonw.exe`
(no console window) + boot trigger:

```cmd
schtasks /Create /F /TN "GRS-SystemTestDB-ReportServer" /SC ONSTART /RU acheng /RL LIMITED /TR "C:\Python311\pythonw.exe C:\git\claude-resource\grs_tools\system_test_db\report_server.py --host 0.0.0.0 --port 8080"
schtasks /Run /TN "GRS-SystemTestDB-ReportServer"
```

Verify it is listening and serving:
```cmd
schtasks /Query /TN "GRS-SystemTestDB-ReportServer"
powershell -Command "(Invoke-WebRequest http://localhost:8080/healthz).Content"
```

Stop / restart:
```cmd
schtasks /End /TN "GRS-SystemTestDB-ReportServer"     REM stop (task stays registered)
schtasks /Run /TN "GRS-SystemTestDB-ReportServer"     REM start again
```

Fully remove:
```cmd
schtasks /Delete /F /TN "GRS-SystemTestDB-ReportServer"
netsh advfirewall firewall delete rule name="GRS-Report-8080"
```

---

## Rebuild on a fresh host (host died / replaced)

1. Point the box's `~/.grs_db.conf` at the live DB (`10.136.218.74`) — step
   Prereq 2.
2. `pip install psycopg2-binary`.
3. Firewall rule — Step 2.
4. Register + start the task — Step 3.
5. If the box's **IP changed**, tell consumers the new `http://<newIP>:8080/`;
   nothing in the server hard-codes an IP (it binds `0.0.0.0`), so no code edit.

That is the whole server: one Python file + these four commands. There is no
database on the report host and no persisted state — it is a stateless view over
the DB, so losing the host loses nothing but the process.

## How "live" works

The server renders on each request (30 s per-release cache). The poll task
(`GRS-SystemTestDB-Poll`, every 5 min) ingests new builds, so a page refresh
after a build lands shows it within one poll interval — no manual regen. The
file-writing CLI (`/grs-report` skill / `db.py report`) still exists for
committed snapshots and is unaffected.

## Notes

- **Scale:** a single render is ~50–160 ms (measured); the cache absorbs
  refreshes and a handful of concurrent viewers. `ThreadingHTTPServer` handles
  concurrent requests. This is sized for a team-internal dashboard, not public
  traffic — for many simultaneous users, front it with a real WSGI server.
- **No auth:** LAN-internal, read-only, non-secret aggregate data. Do not expose
  it outside the `10.136.0.0/16` network without adding auth.
- Task registrations do NOT sync via git (see `SYNC.md`) — that is why Steps 2-3
  are re-run per host.
