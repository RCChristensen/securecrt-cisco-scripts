# $language = "Python3"
# $interface = "1.0"

# Clears the interface counters one port at a time, and lists any port that
# failed. Works on Catalyst IOS / IOS-XE and on SG/CBS small business switches.
#
# For a faster all-at-once clear, use clear_counters.py.

import re

TITLE = "Clear Port Counters"
ICON_WARNING = 48

IOS_PREFIXES = ("gi", "fa", "te", "twe", "fo", "fi", "hu")
# -- if you got an error about an interface that isnt fast ethernet or gigabit, you have to add its prefix here - Love, RCC --
FAKE_IOS_PREFIXES = ("gi", "fa", "te")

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


# == EXTRACTS INTERFACE LIST FROM OUTPUT AND STORES THEM ==
def parse_interfaces(text, prefixes):
    """First column of every line that starts with a known port prefix."""
    pattern = rf"^\s*((?:{'|'.join(prefixes)})[a-z]*\d\S*)"
    return re.findall(pattern, text, re.I | re.M)


def clear_port(scr, port):
    """Clear one port. Returns True if the switch accepted it."""
    scr.Send(f"clear counters {port}\r")
    scr.WaitForString("\n", 5)            # skip the echoed command line
    output = scr.ReadString(["[confirm]", "#"], 5)
    if scr.MatchIndex == 1:
        scr.Send("\r")
        return bool(scr.WaitForString("#", 5))
    return scr.MatchIndex == 2 and not REJECTED.search(output)


def run(scr):
    prompt = get_prompt(scr)
    fake_ios = False # -- Flag for SG/CBS - Because sometimes you need a "lite" version of IOS... --

    # === DISABLE PAGING ON REGULAR CISCO IOS ===
    try:
        send(scr, "terminal length 0")
    except ScriptError:
        # === DETECTS SG/CBS AND TELLS PAGING TO GO AWAY ===
        # -- note: from Cisco's documentation on the datadump command, "This command is relevant only for the current session." --
        # -- you dont need to worry about running a "no datadump" command as it resets for the next session --
        fake_ios = True
        send(scr, "terminal datadump")

    output = send(scr, "show interfaces status", prompt, 60)

    # === SHOWS BARGAIN BRAND INTERFACES (SG/CBS) ===
    if fake_ios:
        ports = parse_interfaces(output, FAKE_IOS_PREFIXES)

    # === "SHOW ME THE MONEY (REGULAR IOS INTERFACES)" - JERRY MAGUIRE ===
    else:
        ports = parse_interfaces(output, IOS_PREFIXES)

    if not ports:
        raise ScriptError(f"No interfaces found. Last output:\n\n{output}")

    # === Sends Clear Commands to Each Port Interface ===
    failed = [port for port in ports if not clear_port(scr, port)]

    # === RE-ENABLE PAGING ON REGULAR IOS ===
    if not fake_ios:
        send(scr, "terminal length 24")

    if failed:
        crt.Dialog.MessageBox(
            f"Failed to clear counters on {prompt[:-1]}:\n\n" + "\n".join(failed),
            TITLE, ICON_WARNING)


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
