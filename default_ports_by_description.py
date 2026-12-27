# $language = "Python3"
# $interface = "1.0"

# Finds every interface whose description starts with a given prefix and runs
# "default interface <port>" on each one, after showing the list for approval.
# Handy for cleaning up temporary ports once an event or project is over.
#
# CHANGES CONFIG: wipes the matched ports back to defaults, then saves.

import re

# ---- User settings ----------------------------------------------------------
# Fill in to skip the popup. Leave blank to be prompted.
DESC_PREFIX = ""          # e.g. "EVENT-"
# -----------------------------------------------------------------------------

TITLE = "Default Ports by Description"
ICON_WARNING = 48
ICON_INFO = 64
BUTTON_YESNO = 4
IDYES = 6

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


def run(scr):
    prefix = setting(DESC_PREFIX, "description prefix")
    prompt = get_prompt(scr)
    hostname = prompt[:-1]

    send(scr, "terminal length 0")
    # Read to the full prompt, not just '#', since a description can contain one
    output = send(scr, "show interfaces status", prompt, 60)

    # Port is the first column. The description must START with the prefix.
    ports = re.findall(rf"^(\S+)[ \t]+{re.escape(prefix)}", output, re.M)
    if not ports:
        raise ScriptError(f"No descriptions on {hostname} start with '{prefix}'.")

    listing = "\n".join(ports)
    answer = crt.Dialog.MessageBox(
        f"Default these {len(ports)} interface(s) on {hostname}?\n\n{listing}",
        TITLE, ICON_WARNING | BUTTON_YESNO)
    if answer != IDYES:
        raise ScriptError("Cancelled. Nothing was changed.")

    send(scr, "configure terminal")
    for port in ports:
        send(scr, f"default interface {port}")
    send(scr, "end")
    save_config(scr)
    send(scr, "terminal length 24")

    crt.Dialog.MessageBox(
        f"Defaulted {len(ports)} interface(s) on {hostname}. Config saved.",
        TITLE, ICON_INFO)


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
