# SecureCRT Cisco Scripts

Python scripts that run inside SecureCRT to automate work on Cisco switches.

| Script | What it does | Written for | Changes config? |
|---|---|---|---|
| `backup_config_tftp.py` | Backs up the running config to a TFTP server | IOS / IOS-XE | Saves running to startup (optional) |
| `backup_config_sftp.py` | Backs up the running config to an SFTP server | IOS / IOS-XE | Saves running to startup (optional) |
| `clear_counters.py` | Clears all interface counters at once | IOS / IOS-XE, SG/CBS | No, resets counters only |
| `clear_port_counters.py` | Clears counters port by port and lists any failures | IOS / IOS-XE, SG/CBS | No, resets counters only |
| `default_ports_by_description.py` | Defaults every port whose description starts with a prefix | IOS / IOS-XE | **Yes** |
| `new_switch_setup.py` | Pushes a hardening baseline to a factory-default access switch, then verifies it | Catalyst IOS-XE, layer 2 | **Yes** |
| `push_commands.py` | Pushes a list of config commands and logs the result | IOS / IOS-XE | **Yes** |
| `qos_policy_deploy.py` | Creates policing and shaping policy-maps | Catalyst 9200, 9300, 3750-X/E, 3850 | **Yes** |
| `qos_policy_deploy_9k.py` | Same policy-maps, without the older-platform support | Catalyst 9200, 9300 | **Yes** |

Try anything marked **Yes** on a lab or spare switch first.

## Requirements

- SecureCRT 9.6 or later
- Python 3 installed and on your PATH

## Usage

1. Connect to the switch and get to the enable prompt (`Switch#`).
2. In SecureCRT, choose **Script > Run** and pick a script.

Each script has its settings at the top. In most of them, a blank setting
brings up a popup, and a filled-in one skips it:

```python
TFTP_SERVER = ""          # blank: asks every time
TFTP_SERVER = "192.0.2.10"  # filled in: no popup
```

### What to set, and where

| Script | Line | Setting | What it is | If you don't set it |
|---|---|---|---|---|
| `backup_config_tftp.py` | 17 | `TFTP_SERVER` | TFTP server IP | Prompts |
| `backup_config_tftp.py` | 18 | `MGMT_VLAN` | Management VLAN number | Prompts |
| `backup_config_tftp.py` | 22 | `NOTE` | Extra text for the file name | Not used |
| `backup_config_sftp.py` | 20 | `SFTP_SERVER` | SFTP server IP | Prompts |
| `backup_config_sftp.py` | 21 | `SFTP_PORT` | SFTP port | Uses 22 |
| `backup_config_sftp.py` | 22 | `SFTP_PATH` | Base folder on the server | Prompts |
| `backup_config_sftp.py` | 23 | `SFTP_USER` | SFTP username | Prompts |
| `backup_config_sftp.py` | 24 | `MGMT_VLAN` | Management VLAN number | Prompts |
| `default_ports_by_description.py` | 14 | `DESC_PREFIX` | Description prefix to match | Prompts |
| `push_commands.py` | 35 | `COMMANDS` | Config commands to push | Asks for a text file |
| `qos_policy_deploy.py` | 19 | `RATES_MBPS` | Rates for 9200/9300, in Mbps | Has defaults |
| `qos_policy_deploy.py` | 24 | `LEGACY_BURST` | Rates and bursts for older switches | Has defaults |
| `qos_policy_deploy_9k.py` | 18 | `RATES_MBPS` | Rates, in Mbps | Has defaults |
| `new_switch_setup.py` | 60-83 | Whole block | See [its guide](new_switch_setup.md) | Won't run |

The two counter scripts have nothing to set.

`new_switch_setup.py` is the exception. It has too many site settings for
popups, so edit the block at the top first. It won't run while the example
values are still there. See [its own guide](new_switch_setup.md) before you
run it.

## Notes

- Passwords and keys are always prompted for and never stored.
- `new_switch_setup.py` types them into the session, so they can appear on
  screen and in a SecureCRT session log.
- The SFTP backup needs a folder named after the switch's IP to exist on the
  server already.
- If you fill in real values, keep that copy outside this repo.

## License

MIT. See `LICENSE`.
