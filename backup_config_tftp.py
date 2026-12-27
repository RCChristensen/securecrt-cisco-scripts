# $language = "Python3"
# $interface = "1.0"

# Backs up the running config to a TFTP server, then runs 'write memory' unless
# SAVE is False.
#
# File name: <switch-ip>-backup<MMDDYYYY>.cfg
# The switch IP is read from the management SVI.
#
# With every setting filled in there are no popups unless something fails.

import datetime
import re

# ---- User settings ----------------------------------------------------------
# Fill these in to skip the popups. Leave blank to be prompted.
TFTP_SERVER = ""          # e.g. "192.0.2.10"
MGMT_VLAN = ""            # e.g. "100"

# Optional text added to the file name, never prompted for.
# "pre-change" gives <switch-ip>-backup<MMDDYYYY>-pre-change.cfg
NOTE = ""

SAVE = True               # write memory after a successful backup
# -----------------------------------------------------------------------------

TITLE = "TFTP Config Backup"
ICON_WARNING = 48

# IOS / IOS-XE error lines ("% Invalid input detected...", "%Error opening...")
REJECTED = re.compile(
    r"^\s*% ?(?:Invalid|Incomplete|Ambiguous|Unknown|Unrecognized|Error|Bad)",
    re.I | re.M)


class ScriptError(Exception):
    """Anything that should stop the run and be shown to the user."""


def setting(value, label, default=""):
    """Return the hardcoded value, or prompt for it if it was left blank."""
    value = value.strip() or crt.Dialog.Prompt(
        f"Enter {label}:", TITLE, default, False).strip()
    if not value:
        raise ScriptError(f"No {label} entered. Nothing was sent.")
    return value


def get_prompt(scr):
    """Return the exec prompt, e.g. 'SW1#'. Raises if not in enable mode."""
    scr.Send("\r")
    while scr.WaitForCursor(1):
        pass
    row = scr.CurrentRow
    prompt = scr.Get(row, 1, row, scr.CurrentColumn - 1).strip()
    if not prompt.endswith("#") or prompt.endswith(")#"):
        raise ScriptError(f"Not at the enable prompt (found '{prompt}').")
    return prompt


def send(scr, cmd, expect="#", timeout=15):
    """Send a command and return its output. Raises on timeout or rejection."""
    scr.Send(cmd + "\r")
    scr.WaitForString("\n", timeout)      # skip the echoed command line
    output = scr.ReadString([expect], timeout)
    if scr.MatchIndex == 0:
        raise ScriptError(f"Timed out waiting for the prompt after: {cmd}")
    if REJECTED.search(output):
        raise ScriptError(f"Switch rejected: {cmd}\n\n{output.strip()}")
    return output


def save_config(scr):
    """Write memory. Waits for [OK] itself, since IOS-XE can print it after
    the prompt has already come back."""
    scr.Send("write memory\r")
    result = scr.WaitForStrings(["[OK]", "[confirm]"], 90)
    if result == 2:                       # NVRAM written by another version
        scr.Send("\r")
        result = scr.WaitForStrings(["[OK]"], 90)
    if result != 1:
        raise ScriptError("'write memory' did not return [OK]. Check the switch.")
    get_prompt(scr)


def get_mgmt_ip(scr, prompt, vlan):
    """Read the switch's own address off the management SVI."""
    output = send(scr, "show ip interface brief", prompt)
    match = re.search(rf"^Vlan{vlan}\s+(\d+(?:\.\d+){{3}})\s", output, re.M)
    if not match:
        raise ScriptError(f"No IP address found on Vlan{vlan}.")
    return match.group(1)


def copy_to_tftp(scr, server, filename):
    """Run the copy, accepting the host and file name already in the URL."""
    scr.Send(f"copy running-config tftp://{server}/{filename}\r")
    scr.WaitForString("\n", 15)           # skip the echoed command line
    while True:
        result = scr.WaitForStrings(
            ["remote host", "Destination filename", "bytes copied",
             "%Error", "% ", "imed out"], 60)
        if result in (1, 2):
            scr.Send("\r")
        elif result == 3:
            get_prompt(scr)
            return
        else:
            raise ScriptError("Backup failed. Check the switch output and "
                              f"that {server} is reachable.")


def run(scr):
    server = setting(TFTP_SERVER, "TFTP server IP")
    vlan = setting(MGMT_VLAN, "management VLAN number")
    prompt = get_prompt(scr)
    send(scr, "terminal length 0")

    switch_ip = get_mgmt_ip(scr, prompt, vlan)
    date = datetime.datetime.now().strftime("%m%d%Y")
    note = f"-{NOTE}" if NOTE else ""
    copy_to_tftp(scr, server, f"{switch_ip}-backup{date}{note}.cfg")

    if SAVE:
        save_config(scr)
    send(scr, "terminal length 24")


def main():
    scr = crt.GetScriptTab().Screen
    scr.Synchronous = True
    try:
        run(scr)
    except ScriptError as exc:
        # Ctrl+C backs out of config mode or a half-answered copy dialog
        scr.Send("\x03")
        if scr.WaitForString("#", 5):
            scr.Send("terminal length 24\r")
            scr.WaitForString("#", 5)
        crt.Dialog.MessageBox(str(exc), TITLE, ICON_WARNING)
    finally:
        scr.Synchronous = False


main()
