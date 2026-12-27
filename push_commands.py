# $language = "Python3"
# $interface = "1.0"

# Pushes a list of config commands to the current switch.
#
# Each command is checked as it goes in. If one is rejected, the script stops
# there and does not save. Every run adds a line to push_commands_log.txt next
# to this script, so you can review a batch of switches afterward.
#
# Commands that ask a question ([confirm], [yes/no]) are not supported.
#
# CHANGES CONFIG: whatever you put in COMMANDS, then saves.

import datetime
import os
import re

# ---- User settings ----------------------------------------------------------
# Config-mode commands, in the order they should run.
#
# Format: one command per line, in double quotes, with a comma at the end.
# Remove the leading # from a line to make it active. For commands that go
# under an interface or line, list the parent first, then its commands:
#
#     "interface Vlan100",
#     "description Management",
#     "exit",
#
# If a command contains double quotes itself, wrap it in single quotes.
#
# Don't add "configure terminal", "end" or "write memory". The script does.
#
# Leave the list empty to pick a text file from a popup instead. In the file,
# put one command per line with no quotes or commas.
COMMANDS = [
    # "clock timezone CST -6",
    # "clock summer-time CDT recurring",
]
SAVE = True               # write memory when every command was accepted
SHOW_POPUP = True         # False = log only, for unattended multi-tab runs
# -----------------------------------------------------------------------------

TITLE = "Push Commands"
ICON_WARNING = 48
ICON_INFO = 64
LOG_PATH = os.path.join(os.path.dirname(crt.ScriptFullName),
                        "push_commands_log.txt")

# IOS / IOS-XE error lines ("% Invalid input detected...", "%Error opening...")
REJECTED = re.compile(
    r"^\s*% ?(?:Invalid|Incomplete|Ambiguous|Unknown|Unrecognized|Error|Bad)",
    re.I | re.M)
# Hides the value after these keywords so credentials don't reach the log
SECRETS = re.compile(r"\b(password|secret|key|community)\s+[^\r\n]+", re.I)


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


def load_commands():
    """Return COMMANDS, or the lines of a file the user picks."""
    if COMMANDS:
        return COMMANDS
    path = crt.Dialog.FileOpenDialog("Choose a command file", "Open", "",
                                     "Text Files (*.txt)|*.txt||")
    if not path:
        raise ScriptError("No command file chosen. Nothing was sent.")
    with open(path, encoding="utf-8-sig") as fh:
        commands = [line.strip() for line in fh if line.strip()]
    if not commands:
        raise ScriptError("The command file is empty. Nothing was sent.")
    return commands


def report(session, message, icon):
    message = SECRETS.sub(r"\1 <hidden>", message)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(f"{stamp}  {session}  {' '.join(message.split())}\n")
    if SHOW_POPUP:
        crt.Dialog.MessageBox(f"{session}\n\n{message}", TITLE, icon)


def main():
    tab = crt.GetScriptTab()
    scr = tab.Screen
    scr.Synchronous = True
    try:
        commands = load_commands()
        get_prompt(scr)
        send(scr, "configure terminal")
        for cmd in commands:
            send(scr, cmd)
        send(scr, "end")
        if SAVE:
            save_config(scr)
        saved = "saved" if SAVE else "NOT saved"
        report(tab.Caption, f"OK: {len(commands)} command(s) accepted, {saved}.",
               ICON_INFO)
    except ScriptError as exc:
        scr.Send("\x03")                  # back out of config mode
        scr.WaitForString("#", 5)
        report(tab.Caption, f"FAILED: {exc}", ICON_WARNING)
    finally:
        scr.Synchronous = False


main()
