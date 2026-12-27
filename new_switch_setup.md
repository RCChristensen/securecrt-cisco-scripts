# new_switch_setup.py

Pushes a hardening and management baseline onto a factory-default Catalyst
access switch, saves it, then reads the key settings back to confirm they
applied.

**This changes the switch's config, including how you log in to it.** Try it on
a spare switch first, and stay on the console until it finishes.

## Before you start

- A factory-default, layer 2 Catalyst running IOS-XE. The script warns you if
  the hostname isn't `Switch`.
- A console connection, at the enable prompt (`Switch#`).
- SecureCRT 9.6 or later, with Python 3 on your PATH.
- **VTP:** the script doesn't configure it. Set the VTP mode you want before
  connecting the uplink.

## 1. Edit the settings

Open the script and fill in the `ENVIRONMENT SETTINGS` block, lines 60 to 83.

| Line | Setting | What it is |
|---|---|---|
| 60 | `ORG_NAME` | Organization name shown in the login banner |
| 61 | `DOMAIN_NAME` | Domain name for the switch |
| 62 | `LOCAL_ADMIN` | Local account, used when RADIUS is unreachable |
| 64, 65 | `MGMT_VLAN`, `MGMT_VLAN_NAME` | Management VLAN number and name |
| 66 | `MGMT_SUBNET` | Management subnet, e.g. `192.0.2.0/24` |
| 67 | `DEFAULT_GATEWAY` | Gateway for the management subnet |
| 69, 70 | `RADIUS_1_NAME`, `RADIUS_1_IP` | First RADIUS server |
| 71, 72 | `RADIUS_2_NAME`, `RADIUS_2_IP` | Second RADIUS server |
| 73 | `RADIUS_GROUP` | Name for the RADIUS server group |
| 75, 76 | `NTP_SERVER_1`, `NTP_SERVER_2` | NTP servers |
| 77, 78 | `CLOCK_TIMEZONE`, `CLOCK_SUMMERTIME` | Time zone, and daylight saving if you use it |
| 80, 81 | `SYSLOG_HOST_1`, `SYSLOG_HOST_2` | Syslog servers |
| 83 | `DHCP_SNOOPING_VLANS` | VLANs to protect with DHCP snooping |

The script won't run while the example addresses, domain or organization name
are still there. Don't put passwords or keys in the file.

## 2. Run it

Choose **Script > Run** in SecureCRT. It asks for:

1. Hostname
2. Password for the local admin account (twice)
3. Enable secret (twice)
4. RADIUS key for each server
5. Management IP address
6. Uplink port, e.g. `Te1/1/1`

It then shows a summary to approve. Cancel any prompt, or leave it blank, and
the script stops without changing the config. Passwords and keys can't contain
`#`, `?` or spaces.

## What it configures

| Area | Settings |
|---|---|
| Logins | RADIUS with local fallback, local-only console login, enable secret |
| SSH | Version 2 only, 4096-bit RSA key |
| VTY lines | SSH in only, no outbound sessions, 15-minute idle timeout |
| Spanning tree | Rapid PVST+, portfast and BPDU guard on access ports, priority 61440 |
| Port protection | DHCP snooping, device tracking policy on the uplink, errdisable recovery after 300 seconds |
| Logging | Syslog, timestamps, login success and failure, config changes with passwords hidden |
| Time | NTP and time zone |
| Services | Password encryption and LLDP on. HTTP, HTTPS, DNS lookup and `service config` off |
| Management | Management VLAN and IP, default gateway, Vlan1 interface shut down, IP routing off |
| Uplink | One trunk port, trusted for DHCP snooping |
| Banner | Login banner with a legal notice |

## If something goes wrong

- **A command is rejected:** the script stops there and doesn't save. The
  message shows which command failed. Reload the switch without saving to
  discard what was applied.
- **Some settings "did not read back":** the config was saved, but those items
  need checking by hand.
- **The log:** `new_switch_setup_log.txt`, next to the script. It's only written
  when something goes wrong, and passwords and keys are removed from it.

## Good to know

- **DHCP servers:** once snooping is on, DHCP replies are only accepted from the
  uplink. A DHCP server on any other port needs `ip dhcp snooping trust`.
- **BPDU guard:** plugging another switch into an access port shuts that port
  down. It retries after 300 seconds.
- **Management IP:** it stays down until the uplink is connected.
- **Secrets on screen:** the switch echoes passwords and keys as the script types
  them, so they also end up in any SecureCRT session log. Turn session logging
  off while you run it.
- **RADIUS keys on the switch:** they're stored as type 7, which is easy to
  reverse. Treat config backups as sensitive.
