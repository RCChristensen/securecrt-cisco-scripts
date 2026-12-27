# $language = "Python3"
# $interface = "1.0"

# Clears the interface counters on every port.
#
# Works on Catalyst IOS / IOS-XE, which asks for [confirm], and on SG/CBS
# small business switches, which don't. Silent on success.

import re

TITLE = "Clear Counters"
ICON_WARNING = 48

# Tried in order until one is accepted
COMMANDS = ("clear counters", "clear interface counters")

# IOS / IOS-XE error lines ("% Invalid input detected...", "%Error opening...")
REJECTED = re.compile(
    r"^\s*% ?(?:Invalid|Incomplete|Ambiguous|Unknown|Unrecognized|Error|Bad)",
    re.I | re.M)


class ScriptError(Exception):
    """Anything that should stop the run and be shown to the user."""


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


def clear_counters(scr, cmd):
    """Run one clear command. Returns True if the switch accepted it."""
    scr.Send(cmd + "\r")
    scr.WaitForString("\n", 5)            # skip the echoed command line
    output = scr.ReadString(["[confirm]", "#"], 10)
    if scr.MatchIndex == 1:
        scr.Send("\r")
        return bool(scr.WaitForString("#", 10))
    return scr.MatchIndex == 2 and not REJECTED.search(output)


def main():
    tab = crt.GetScriptTab()
    scr = tab.Screen
    scr.Synchronous = True
    try:
        get_prompt(scr)
        if not any(clear_counters(scr, cmd) for cmd in COMMANDS):
            raise ScriptError("Command not supported, or no response.")
    except ScriptError as exc:
        crt.Dialog.MessageBox(f"Counters not cleared on {tab.Caption}.\n\n{exc}",
                              TITLE, ICON_WARNING)
    finally:
        scr.Synchronous = False


main()
