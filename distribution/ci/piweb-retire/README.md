# Retire the legacy Pi Web gateways (owner block)

Cockpit hosts set up before 2026-11-17 run three system units from Woow_cockpit:

| unit | listens | used by |
| --- | --- | --- |
| `woowtech-piweb-gateway.service` | LAN address, port 19094 (plain HTTP) | the Pi Web tool when Cockpit is opened by LAN address over HTTP |
| `woowtech-piweb-gateway-vpn.service` | VPN (tailnet) address, port 19094 | the same over the VPN address |
| `woowtech-piweb-gateway-public.service` | 127.0.0.1:19095 | the Pi Web tool on the public HTTPS Cockpit hostname, through the PWA front (`/pi-web/`) |

Woow_cockpit 2026.12.28.1 (`pi-web-integration/deploy.py`) knows exactly one Pi entrance per host. Its
`cloudflare` mode keeps only the public unit (same name, byte-identical unit file) with a newer gateway program and
a Pi Web package that embeds Pi only on the public origin. Its installer refuses while the LAN or VPN unit is
active and leaves their retirement to the administrator. Golden images already ship without them.

`owner-retire-legacy-piweb.sh` is that retirement, as one block for the Cockpit terminal:

- `check`: read only, no root, writes nothing; prints the preconditions and what a real run would change.
- `switch`: installs the upstream cloudflare-mode files (rendered by the pinned `deploy.py --output`), restarts the
  public unit and checks it answers (files are put back if it does not), then stops and disables the LAN and VPN
  units.
- `retire-only`: only stops and disables the LAN and VPN units.

Preconditions (a real run refuses with exit 3 and changes nothing otherwise): the public unit is installed, active,
enabled and answers; the PWA front on 127.0.0.1:29091 sends `/pi-web/` to it; the legacy units run the legacy
gateway program from `/etc/systemd/system`; nobody holds a connection to them right now; enough disk; for `switch`
also Node.js 20+, a valid brand profile, no other recorded Pi mode, the pinned source intact, and the installed
public unit equal to the upstream one for its origin. Everything it may change is copied first into a root-owned
0700 directory under `/var/backups/woow-piweb-retire/` with `SHA256SUMS`, checked against the originals. A second
run reports `ALREADY DONE`. Unit files stay in place (disabled). Log: `/var/log/woow-owner-step/<time>-piweb-retire.log`.

Unit names are the upstream ones; addresses, ports and the public origin are read from the installed units at run
time. Nothing in the block is specific to one machine.

## CI

`.github/workflows/piweb-retire-e2e.yml` runs `run.sh` once per option on a throwaway GitHub-hosted runner: the
legacy units and package of Woow_cockpit 93c97578 on documentation addresses, the upstream PWA front, stand-in
backends (`standins.py`), the read-only check under strace (no write system calls), refusal paths (connection in
use, public unit stopped, front down, edited public unit) that must change nothing, the real run pasted by a second
sudo account through `../update-path/ptypaste.py` (it types the account's generated, masked password at the real
sudo prompt), outcome, backups, RESULT block and log mode, a second run, and the upstream `deploy.py --apply`:
refused before, accepted after. Closed ports must refuse the connection (curl exit 7).

The third job, `switch-putback` (`putback.sh`), starts the switch for real while a fixture makes the restarted
public gateway unreachable: a drop-in on the public unit starts a oneshot unit after each start that adds a firewall
rule rejecting connections to the public listener whenever the new gateway program is on disk (and removes it when
the old one is back). The block must exit 4 with every replaced file back byte for byte (against the pre-run
snapshot and the backup), the old program answering, and the LAN and VPN units untouched (same main PID and start
time); a second paste with the fault still there does the same. With the rule kept for every program it must exit
5 and tell the owner to stop and paste the RESULT block back. A put-back copy that really fails (the fixture makes
the new `app.js` immutable with `chattr +i`) must give exit 5 with the STOP line and a RESULT that cannot be read as
success, with the backup still verifying. A package file absent before the switch (`style.css` is removed first)
must be absent again after every put-back: the block records each package file as present or absent in `MANIFEST`,
and after a put-back compares every file with its backup copy (content, mode, owner). Without the fixture, a last
run finishes (DONE).
The RESULT block always ends with a `next` line that says what the owner does now.
