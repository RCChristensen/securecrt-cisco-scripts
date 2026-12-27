# $language = "Python3"
# $interface = "1.0"

# Creates a standard set of rate-limit policy-maps (POLICE-10M, SHAPE-10M, ...)
# using the right syntax for the platform, which is read from 'show version'.
# Creates the policy-maps only. It does not attach them to any interface.
#
#   Catalyst 9200 / 9300          POLICE-* and SHAPE-*
#   Catalyst 3750-X/E and 3850    POLICE-* only
#
# CHANGES CONFIG: adds policy-maps, then saves. If the switch rejects a
# command, the script stops there and does not save.

import re

# ---- User settings ----------------------------------------------------------
# Catalyst 9000: rates in Mbps. CIR is set 12% above the nominal rate so
# protocol overhead doesn't eat into the advertised speed.
RATES_MBPS = (10, 25, 50, 100, 250, 500, 1000)
CIR_PER_MBPS = 1120000
BURST_DIVISOR = 50        # bc = CIR / 50

# Older platforms: rate in Mbps -> burst in bytes
LEGACY_BURST = {10: 250000, 25: 350000, 50: 500000,
                100: 750000, 250: 1000000, 500: 1000000}
# -----------------------------------------------------------------------------

TITLE = "QoS Policy Deployment"
ICON_WARNING = 48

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


def policy_map(name, action):
    """Commands for one policy-map with a single class-default action."""
    return [f"policy-map {name}", "class class-default", action, "exit"]


def modern_commands():
    commands = []
    for rate in RATES_MBPS:
        cir = rate * CIR_PER_MBPS
        commands += policy_map(
            f"POLICE-{rate}M",
            f"police cir {cir} bc {cir // BURST_DIVISOR} "
            f"conform-action transmit exceed-action drop")
        commands += policy_map(f"SHAPE-{rate}M", f"shape average {cir}")
    return commands


def legacy_commands():
    commands = []
    for rate, burst in LEGACY_BURST.items():
        commands += policy_map(
            f"POLICE-{rate}M",
            f"police {rate * CIR_PER_MBPS} {burst} exceed-action drop")
    return commands


def classify(version):
    """Sort the switch into a group from its 'show version' output."""
    if re.search(r"\bC9[23]00", version, re.I):
        return "Tricked_the_CEO_Into_Replacing_Dying_Equipment"
    if re.search(r"\bC(?:3750[XE]|3850)", version, re.I):
        return "the_CEO_Needs_To_Save_Money"

    #L Output and Cant Find Model Version
    raise ScriptError("Unsupported model. Expected a Catalyst 9200, 9300, "
                      "3750-X/E or 3850. Nothing was changed.")


def run(scr):
    prompt = get_prompt(scr)
    send(scr, "terminal length 0")
    device_type = classify(send(scr, "show version", prompt, 30))

    #Run Real Cisco IOS Like God Intended
    if device_type == "Tricked_the_CEO_Into_Replacing_Dying_Equipment":
        commands = modern_commands()

    #Run Pre-Historic Syntax
    elif device_type == "the_CEO_Needs_To_Save_Money":
        commands = legacy_commands()

    send(scr, "configure terminal")
    for cmd in commands:
        send(scr, cmd)
    send(scr, "end")
    save_config(scr)
    send(scr, "terminal length 24")
    crt.Session.SetStatusText(f"QoS policies deployed: {prompt[:-1]}")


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
