# $language = "Python3"
# $interface = "1.0"

# Backs up the running config to an SFTP server, then runs 'write memory' unless
# SAVE is False.
#
# Destination: <SFTP_PATH>/<switch-ip>/<switch-ip>-backup<MMDDYYYY>[-note].cfg
# The switch IP is read from the management SVI.
#
# The <switch-ip> folder must already exist on the server. The IOS SFTP client
# can't create directories.
#
# The password is always prompted for (masked) and never stored.

import datetime
import re

# ---- User settings ----------------------------------------------------------
# Fill these in to skip the popups. Leave blank to be prompted.
SFTP_SERVER = ""          # e.g. "192.0.2.10"
SFTP_PORT = "22"
SFTP_PATH = ""            # e.g. "switch-backups"
SFTP_USER = ""            # blank = prompt, pre-filled with your switch login
MGMT_VLAN = ""            # e.g. "100"
ASK_FOR_NOTE = True       # offer to add a note to the file name
SAVE = True               # write memory after a successful backup
# -----------------------------------------------------------------------------

TITLE = "SFTP Config Backup"
ICON_WARNING = 48
ICON_INFO = 64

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


def logged_in_user(scr, prompt):
    """Best guess at the current login, from the '*' row of 'show users'."""
    output = send(scr, "show users", prompt)
    match = re.search(r"^\*\s+\d+\s+\S+\s+\d+\s+(\S+)", output, re.M)
    # With no username on the line, the next column along is 'idle'
    return match.group(1) if match and match.group(1) != "idle" else ""


def ask_note():
    """Optional file name note, reduced to characters that are safe in a URL."""
    note = crt.Dialog.Prompt(
        "Optional note for the file name (e.g. 'pre network changes').\n"
        "Leave blank for the standard name:", TITLE, "", False)
    note = re.sub(r"\s+", "-", note.strip())
    return re.sub(r"[^A-Za-z0-9._-]", "", note)


def copy_to_sftp(scr, url, password):
    """Run the copy, accepting the details already in the URL."""
    scr.Send(f"copy running-config {url}\r")
    scr.WaitForString("\n", 15)           # skip the echoed command line
    password_sent = False
    while True:
        result = scr.WaitForStrings(
            ["remote host", "Destination username", "Destination filename",
             "assword:", "bytes copied",
             "%Error", "% ", "denied", "imed out"], 60)
        if result in (1, 2, 3):
            scr.Send("\r")
        elif result == 4 and not password_sent:
            scr.Send(password + "\r")
            password_sent = True
        elif result == 5:
            get_prompt(scr)
            return
        elif result == 4:
            raise ScriptError("Backup failed: the server rejected the password.")
        else:
            raise ScriptError("Backup failed. Check the switch output, and that "
                              "the <switch-ip> folder exists on the server.")


def run(scr):
    prompt = get_prompt(scr)
    send(scr, "terminal length 0")

    server = setting(SFTP_SERVER, "SFTP server IP")
    port = setting(SFTP_PORT, "SFTP port", "22")
    path = setting(SFTP_PATH, "SFTP base folder").strip("/")
    vlan = setting(MGMT_VLAN, "management VLAN number")
    user = SFTP_USER or setting("", "SFTP username", logged_in_user(scr, prompt))
    password = crt.Dialog.Prompt(f"SFTP password for {user}:", TITLE, "", True)
    if not password:
        raise ScriptError("No password entered. Backup not started.")

    switch_ip = get_mgmt_ip(scr, prompt, vlan)
    date = datetime.datetime.now().strftime("%m%d%Y")
    note = ask_note() if ASK_FOR_NOTE else ""
    filename = f"{switch_ip}-backup{date}{'-' + note if note else ''}.cfg"

    copy_to_sftp(scr, f"sftp://{user}@{server}:{port}/{path}/{switch_ip}/{filename}",
                 password)
    if SAVE:
        save_config(scr)
    send(scr, "terminal length 24")
    crt.Dialog.MessageBox(f"Backup complete: {filename}", TITLE, ICON_INFO)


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
