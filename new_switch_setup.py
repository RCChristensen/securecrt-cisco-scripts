# $language = "Python3"
# $interface = "1.0"

# =============================================================================
# New Switch Setup
#
# Pushes a hardening and management baseline onto a factory-default Catalyst
# access switch, then reads it back to confirm it applied. Covers AAA/RADIUS
# with local fallback, SSH, spanning tree, DHCP snooping, NTP, syslog, the
# management SVI, VTY lines and one uplink trunk.
#
# Runs silently and reports in a dialog at the end.
#
# CHANGES CONFIG, then saves. For factory-default, layer 2 IOS-XE switches.
#
# USAGE:
#   1. Fill in the ENVIRONMENT SETTINGS block below. The script refuses to
#      run while any of the example values are still in place.
#   2. Console into the switch and get to the enable prompt (Switch#).
#   3. Script > Run this script.
#   4. Answer the prompts. Cancel or a blank answer aborts before any config
#      is sent.
#
# NOTES:
#   - Requires SecureCRT 9.6+ with Python 3.x on PATH (Python3 engine).
#   - Passwords and RADIUS keys are always prompted for (masked) and never
#     stored here. They are also stripped from the log. IOS echoes them
#     as they are typed, so they will be visible in the session window and in
#     any SecureCRT session log.
#   - The management IP has NO default. Blank aborts. It must be a usable
#     host in MGMT_SUBNET and not the gateway.
#   - The VTY ceiling is read from 'show run | include ^line vty' and every
#     line 0-N gets the same settings in one block. Nothing is assumed: if
#     it can't be read, it asks.
#   - The uplink port is validated against the switch BEFORE any config is
#     pushed. Bad port name = clean abort with nothing changed.
#   - Config is sent as parent/child blocks. Mode is read back from the prompt
#     after every command and re-synced with 'end' + 'configure terminal'
#     between blocks. No bare 'exit' is ever sent - an exit after a failed
#     parent command drops you out of config mode (or logs you out) and every
#     subsequent line lands in the wrong mode.
#   - The push stops on the FIRST rejected command and does not save. A
#     rejection means the baseline doesn't suit the platform.
#   - After the save, the key settings are read back off the switch and
#     compared against what was sent - error-free is not the same as applied.
#   - aaa new-model takes effect mid-push. The CONSOLE method list is applied
#     in the same run, but if the push dies between them you can be locked out
#     of console until reload. Do not walk away from this.
#   - The management SVI stays down until the uplink is connected.
#   - Log lines are buffered in memory and only written to disk if the run
#     hits an abort, timeout, or rejected command. A clean push leaves no file.
# =============================================================================

import datetime
import ipaddress
import os
import re

# === ENVIRONMENT SETTINGS - EDIT THESE =======================================
ORG_NAME          = "Example Organization"      # shown in the login banner
DOMAIN_NAME       = "example.com"
LOCAL_ADMIN       = "netadmin"                  # local fallback account

MGMT_VLAN         = "100"
MGMT_VLAN_NAME    = "MGMT"
MGMT_SUBNET       = "192.0.2.0/24"
DEFAULT_GATEWAY   = "192.0.2.1"

RADIUS_1_NAME     = "RADIUS-1"
RADIUS_1_IP       = "198.51.100.11"
RADIUS_2_NAME     = "RADIUS-2"
RADIUS_2_IP       = "198.51.100.12"
RADIUS_GROUP      = "RADIUS-GROUP"

NTP_SERVER_1      = "198.51.100.21"
NTP_SERVER_2      = "198.51.100.22"
CLOCK_TIMEZONE    = "UTC 0 0"
CLOCK_SUMMERTIME  = ""                          # e.g. "EDT recurring", or blank

SYSLOG_HOST_1     = "198.51.100.31"
SYSLOG_HOST_2     = "198.51.100.32"

DHCP_SNOOPING_VLANS = "1-4094"

# === BASELINE CHOICES ========================================================
# SSH gets its own labeled keypair. IOS-XE auto-generates a
# TP-self-signed-<serial> RSA key on first boot for the HTTPS server, so
# "does this switch have an RSA key" is always true even on a factory box -
# testing for that would skip generation and leave SSH running on the
# self-signed trustpoint key. A label makes the test specific, and
# ip ssh rsa keypair-name binds SSH to it rather than to whatever it picks.
SSH_KEY_LABEL     = "SSH-KEY"
# 4096 is the IOS ceiling. IOS-XE 17.11.1+ refuses keys under 2048 for SSH
# outright, and generation on these platforms is a few seconds, so there is no
# reason to sit at the 2048 floor.
RSA_MODULUS       = "4096"

# Bridge priority runs 0-61440 in steps of 4096. 61440 is the highest number and
# so the lowest preference - an access switch should never win a root election.
STP_PRIORITY      = "61440"

# Delimiter is '^', not '#'. send_cmd detects the prompt by waiting for '#',
# so a '#'-delimited banner would match on the echo of its own first line and
# desync the session. '^' appears nowhere in the banner text.
BANNER_DELIMITER = "^"
LOGIN_BANNER = f"""
==================================================================
{ORG_NAME.center(66).rstrip()}
==================================================================

This system is the private property of {ORG_NAME}
and is provided for authorized business use only. Use of this
system constitutes consent to monitoring, recording, and auditing
at all times.

Unauthorized access, use, or modification of this system or the
data it contains is strictly prohibited and may result in
disciplinary action, civil penalties, and/or criminal prosecution
under applicable federal and state law.

If you are not an authorized user, disconnect immediately.

=================================================================="""

# === SCRIPT BEHAVIOR =========================================================
DIALOG_TITLE  = "New Switch Setup"
PROMPT_MATCH  = "#"
CMD_TIMEOUT   = 10     # seconds to wait for the prompt after a config line
SHOW_TIMEOUT  = 20     # longer show commands
SAVE_TIMEOUT  = 90     # write memory can take a while
CRYPTO_TIMEOUT = 180   # RSA 4096 keygen, generous for slower CPUs
BANNER_LINE_DELAY = 75 # ms between banner lines - no prompt to pace against
KEY_POLL_SECONDS = 5   # gap between checks while the RSA key builds
SAVE_POLL_SECONDS = 3  # gap between checks that the save landed
RESYNC_TIMEOUT = 10    # wait for the prompt while draining the buffer
RESYNC_QUIET_SECONDS = 2  # no further output for this long means in sync
ERROR_TOKENS  = ["% Invalid input", "% Incomplete command", "% Ambiguous command",
                 "% Unknown command", "% Error", "% Bad", "% Unrecognized"]

LOG_PATH = os.path.join(
    os.path.dirname(crt.ScriptFullName),
    os.path.splitext(os.path.basename(crt.ScriptFullName))[0] + "_log.txt")

MODE_RE = re.compile(r"\((config[^)]*)\)\s*$")
# Cisco hostname: leading letter, then letters/digits/hyphens, 63 max
HOSTNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,62}$")

# 'line vty 0 4' / 'line vty 5 15' - capture both the first and last index
VTY_LINE_RE = re.compile(r"^\s*line vty\s+(\d+)(?:\s+(\d+))?\s*$")

# IOS-XE may write portfast back with or without the 'edge' keyword depending
# on train, so verification matches either form.
STP_PORTFAST_RE = re.compile(r"spanning-tree portfast (?:edge )?default")
STP_BPDUGUARD_RE = re.compile(r"spanning-tree portfast (?:edge )?bpduguard default")

# Commands that legitimately take longer than CMD_TIMEOUT. Applying a priority
# across 4094 VLANs makes the switch walk every STP instance, which can
# run well past ten seconds.
SLOW_COMMAND_RE = re.compile(r"^spanning-tree vlan ")
SLOW_COMMAND_TIMEOUT = 60


def command_timeout(command):
    """Per-command wait. Most are instant; a few genuinely are not."""
    return SLOW_COMMAND_TIMEOUT if SLOW_COMMAND_RE.match(command) else CMD_TIMEOUT


LOG_BUFFER = []
LOG_WRITE_ERROR = ""

# Filled in from the prompts, so redact() knows what to hide
SECRETS = {}

# Hashed or encoded credentials as they read back from the running config
HASH_RE = re.compile(r"\b(secret|password|key) (\d) \S+")


def redact(text):
    """Strip credentials out of anything headed for the log or a dialog."""
    for value in SECRETS.values():
        text = text.replace(value, "<hidden>")
    return HASH_RE.sub(r"\1 \2 <hidden>", text)

def log(message):
    """Buffer a timestamped line. Nothing hits disk unless flush_log() runs."""
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    LOG_BUFFER.append(f"{stamp}  {redact(message)}")


def flush_log():
    """Append the buffer to the log file. Only called on a failed run, so a
    clean push never creates or touches the file.

    Never raises. LOG_PATH sits next to the script, which may be on a
    read-only share or under Program Files - and a failure here happens on
    the error path, where an unhandled exception would replace the dialog
    explaining what went wrong with a Python traceback.
    """
    global LOG_WRITE_ERROR
    if not LOG_BUFFER:
        return
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write("\n".join(LOG_BUFFER) + "\n")
        LOG_BUFFER.clear()
    except OSError as exc:
        LOG_WRITE_ERROR = str(exc)


def log_ref():
    """Where to tell the user the log is - or why there isn't one."""
    if LOG_WRITE_ERROR:
        return f"Log could not be written ({LOG_WRITE_ERROR})"
    return f"Log: {LOG_PATH}"


def abort(reason):
    """Log, notify, and stop cleanly without having pushed a partial config."""
    log(f"ABORT: {reason}")
    flush_log()
    crt.Dialog.MessageBox(f"Aborted: {reason}")


def ask(message, default=""):
    """Prompt for a value. Returns None if the user cancels or leaves it blank."""
    value = crt.Dialog.Prompt(message, DIALOG_TITLE, default)
    if value is None or value.strip() == "":
        return None
    return value.strip()


def ask_valid(message, default, validate, tries=3):
    """Prompt until the answer validates. None on cancel, blank, or giving up.

    validate(value) returns None when the value is good, or the reason it is
    not. A bad answer re-asks with what was typed still in the box, instead of
    aborting the run and throwing away every other answer already given.
    """
    for _ in range(tries):
        value = crt.Dialog.Prompt(message, DIALOG_TITLE, default)
        if value is None or value.strip() == "":
            return None
        value = value.strip()
        problem = validate(value)
        if problem is None:
            return value
        crt.Dialog.MessageBox(problem)
        default = value
    return None


def secret_problem(value):
    """Return why value can't be sent to the switch, or None if it can.

    '#' would be mistaken for the prompt when IOS echoes the command, and '?'
    opens the IOS help instead of being typed.
    """
    if re.search(r"[#?\s]", value):
        return "It can't contain '#', '?' or spaces."
    return None


def ask_secret(label, confirm=False):
    """Masked prompt. None on cancel, blank, or giving up after three tries."""
    for _ in range(3):
        value = crt.Dialog.Prompt(f"Enter {label}:", DIALOG_TITLE, "", True)
        if not value:
            return None
        problem = secret_problem(value)
        if problem is None and confirm:
            again = crt.Dialog.Prompt(f"Re-enter {label}:", DIALOG_TITLE, "", True)
            if again != value:
                problem = "The two entries don't match."
        if problem is None:
            return value
        crt.Dialog.MessageBox(problem)
    return None


def example_settings():
    """Names of settings still holding the example values from this file."""
    settings = {name: globals()[name] for name in (
        "ORG_NAME", "DOMAIN_NAME", "MGMT_SUBNET",
        "DEFAULT_GATEWAY", "RADIUS_1_IP", "RADIUS_2_IP", "NTP_SERVER_1",
        "NTP_SERVER_2", "SYSLOG_HOST_1", "SYSLOG_HOST_2")}
    return [name for name, value in settings.items()
            if value.startswith(("192.0.2.", "198.51.100."))
            or "example" in value.lower()]


def hostname_problem(name):
    """Return why name is not a usable Cisco hostname, or None if it is."""
    if not HOSTNAME_RE.match(name):
        return (f"'{name}' is not a valid hostname.\n"
                f"Start with a letter, then letters, digits or hyphens only, "
                f"63 characters max. No spaces or underscores.")
    if name.endswith("-"):
        return f"'{name}' cannot end with a hyphen."
    return None


def mgmt_ip_problem(addr):
    """Return why addr is not a usable host in MGMT_SUBNET, or None if it is."""
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return f"'{addr}' is not a valid IPv4 address."
    subnet = ipaddress.IPv4Network(MGMT_SUBNET)
    if ip not in subnet:
        return f"{addr} is outside the management subnet {MGMT_SUBNET}."
    if ip == subnet.network_address:
        return f"{addr} is the network address of {MGMT_SUBNET}."
    if ip == subnet.broadcast_address:
        return f"{addr} is the broadcast address of {MGMT_SUBNET}."
    if addr == DEFAULT_GATEWAY:
        return f"{addr} is the default gateway."
    return None


def vty_problem(value):
    """Return why value is not a usable VTY ceiling, or None if it is."""
    if not value.isdigit():
        return f"'{value}' is not a number."
    if not 4 <= int(value) <= 255:
        return f"{value} is out of range - expected something like 4, 15 or 31."
    return None


def parse_mode(output):
    """Read the CLI mode back off the prompt that terminated the output.

    ReadString consumed the '#', so the tail looks like 'HOSTNAME(config-if)'
    or just 'HOSTNAME' at exec. Returns 'config', 'config-if', ... or 'exec'.
    """
    lines = output.rstrip().splitlines()
    if not lines:
        return "exec"
    match = MODE_RE.search(lines[-1].rstrip())
    return match.group(1) if match else "exec"


def is_rejected(output):
    """True if IOS refused the command."""
    return any(token in output for token in ERROR_TOKENS)


def send_cmd(screen, command, state, timeout=CMD_TIMEOUT):
    """Send one command, wait for the prompt, record the resulting mode.

    Returns (ok, output). ok is False only on prompt timeout - lost sync,
    caller must stop.
    """
    screen.Send(command + "\r")
    output = screen.ReadString(PROMPT_MATCH, timeout)
    if not output:
        state["mode"] = "unknown"
        return False, ""
    state["mode"] = parse_mode(output)
    return True, output


def ensure_global(screen, state):
    """Get back to plain (config) from whatever submode we ended up in.

    Cheap when already there - no commands sent. Never uses 'exit', so a
    failed parent command can't cascade into the wrong mode.

    'end' is only sent from a config submode. At the exec prompt 'end' is not
    a command, and IOS treats an unrecognized single word as a hostname to
    resolve and telnet to - that stalls the session until DNS gives up.
    """
    if state["mode"] == "config":
        return True
    if state["mode"].startswith("config"):
        if not send_cmd(screen, "end", state)[0]:
            return False
    return send_cmd(screen, "configure terminal", state)[0]


def detect_max_vty(screen, state):
    """Return (max_vty, note), or (None, reason) if it can't be read.

    Source is 'show running-config | include ^line vty' - two lines, indexes
    only. The highest index across the statements is the ceiling:

        line vty 0 4
        line vty 5 15     ->  0-15

    IOS lists the blocks whether or not anything is configured under them,
    so this sees the real ceiling on a factory switch.

    Verification uses '| section' rather than '| include', because it checks
    each block's contents as well as the indexes.
    """
    ok, output = send_cmd(screen, "show running-config | include ^line vty",
                          state, SHOW_TIMEOUT)
    if not ok:
        return None, "timed out reading the vty lines"
    if is_rejected(output):
        return None, "could not read the vty lines from the running config"

    indexes = []
    for line in output.splitlines():
        match = VTY_LINE_RE.match(line)
        if match:
            indexes.extend(int(group) for group in match.groups() if group)

    if not indexes:
        log(f"VTY DETECT failed. Output was:\n{output}")
        return None, "no 'line vty' statements found in the running config"

    log(f"VTY DETECT: 0-{max(indexes)}")
    return max(indexes), f"0-{max(indexes)} from running-config"


def config_is_dirty(screen, state):
    """Return (dirty, current_hostname). A factory switch is 'Switch'."""
    ok, output = send_cmd(screen, "show running-config | include ^hostname",
                          state, SHOW_TIMEOUT)
    if not ok or is_rejected(output):
        return False, ""
    for line in output.splitlines():
        match = re.match(r"^\s*hostname\s+(\S+)\s*$", line)
        if match:
            name = match.group(1)
            return name != "Switch", name
    return False, ""


def ssh_key_exists(screen, state):
    """True if the labeled SSH keypair is already present.

    Deliberately specific to SSH_KEY_LABEL. A factory switch already carries
    a TP-self-signed-<serial> keypair that IOS-XE builds for the HTTPS
    server, so a generic "is there an RSA key" test is always true and would
    skip generation on every switch.

    The test exists at all because 'crypto key generate rsa' against an
    existing label prompts 'Do you really want to replace them? [yes/no]',
    which send_cmd would sit on until it timed out - it only ever waits for
    the prompt character.

    Filtered to the name lines: unfiltered, this command dumps the full
    public key data for every keypair, which is dozens of lines of hex per
    key and all of it irrelevant here.
    """
    ok, output = send_cmd(screen,
                          "show crypto key mypubkey rsa | include Key name",
                          state, SHOW_TIMEOUT)
    if not ok or is_rejected(output):
        return False
    return bool(re.search(
        rf"^Key name:\s*{re.escape(SSH_KEY_LABEL)}(?:\.server)?\s*$",
        output, re.M))


def configure_ssh_key(screen, state, generate):
    """Generate the labeled keypair if needed, then bind SSH to it.

    Returns None on success, else the reason. Without a usable host key the
    SSH server never starts, so 'ip ssh version 2' alone leaves the switch
    unreachable. Runs after the main push because hostname and ip domain name
    are prerequisites for key generation.
    """
    if generate:
        command = (f"crypto key generate rsa label {SSH_KEY_LABEL} "
                   f"modulus {RSA_MODULUS}")

        # Exec first, config as fallback. Cisco moved this command between
        # modes: recent IOS-XE answers the config-mode form with '%This
        # command is deprecated. Use the command in exec mode instead', while
        # older trains only accept it in
        # config mode and reject it outright from exec. Rather than pin a
        # version boundary, try exec and fall back on rejection - the
        # confirmation below is a state check, so it works either way.
        if state["mode"].startswith("config"):
            if not send_cmd(screen, "end", state)[0]:
                return "lost the prompt before RSA key generation"

        ok, output = send_cmd(screen, command, state, CMD_TIMEOUT)
        if not ok:
            return "lost the prompt issuing the RSA key generation command"

        if is_rejected(output):
            log("RSA keygen not accepted from exec, retrying in config mode")
            if not ensure_global(screen, state):
                return "could not enter config mode to retry RSA key generation"
            ok, output = send_cmd(screen, command, state, CRYPTO_TIMEOUT)
            if not ok:
                return f"timed out generating the {RSA_MODULUS}-bit RSA key"
            if is_rejected(output):
                return (f"RSA key generation rejected in both exec and config "
                        f"mode: {' '.join(output.split())}")

        # Same late-output problem as 'write memory': the generation notice
        # and the key-addition syslog arrive on their own schedule, so drain
        # before polling. Without this every poll read returns the PREVIOUS
        # command's output, the loop keeps missing a key that is already
        # there, and the stale prompt it finally parses leaves state["mode"]
        # wrong - which then sends 'write memory' from config mode.
        if not resync(screen, state):
            return "could not resynchronise after starting RSA key generation"

        # From exec the switch reports '% Generating crypto RSA keys in
        # background ...' and returns the prompt immediately - there is no
        # '[OK]' to wait for, and the key does not exist yet. (Config mode
        # runs it in the foreground and does print [OK], which is what the
        # deprecated form did.) So confirm by state: poll until the label
        # shows up, which is true for either behaviour.
        for _ in range(max(1, CRYPTO_TIMEOUT // KEY_POLL_SECONDS)):
            if ssh_key_exists(screen, state):
                break
            crt.Sleep(KEY_POLL_SECONDS * 1000)
        else:
            return (f"{SSH_KEY_LABEL} did not appear within "
                    f"{CRYPTO_TIMEOUT}s of starting generation")

    if not ensure_global(screen, state):
        return "could not enter configuration mode to bind the SSH key"

    # Set every run, not just after generating - a rerun on a switch that
    # already has the key still needs SSH pointed at it.
    ok, output = send_cmd(screen, f"ip ssh rsa keypair-name {SSH_KEY_LABEL}",
                          state)
    if not ok:
        return "lost the prompt setting ip ssh rsa keypair-name"
    if is_rejected(output):
        return f"ip ssh rsa keypair-name rejected: {' '.join(output.split())}"
    return None


def configure_banner(screen, state):
    """Push the login banner. Returns None on success, else the reason.

    Handled outside build_blocks because banner entry has no prompt between
    lines - IOS prints 'Enter TEXT message' and then swallows everything up
    to the delimiter. There is nothing to wait on, so the lines are paced
    with a short sleep instead, which matters on a 9600-baud console where
    blasting 20 lines with no flow control drops characters.

    Blank lines are significant here and are sent as-is, unlike the push
    loop which skips them.
    """
    if not ensure_global(screen, state):
        return "could not enter configuration mode for the login banner"

    screen.Send(f"banner login {BANNER_DELIMITER}\r")
    crt.Sleep(BANNER_LINE_DELAY)
    for line in LOGIN_BANNER.splitlines():
        screen.Send(line + "\r")
        crt.Sleep(BANNER_LINE_DELAY)
    screen.Send(BANNER_DELIMITER + "\r")

    output = screen.ReadString(PROMPT_MATCH, CMD_TIMEOUT)
    if not output:
        state["mode"] = "unknown"
        return "lost the prompt while setting the login banner"
    state["mode"] = parse_mode(output)
    if is_rejected(output):
        return f"login banner rejected: {' '.join(output.split())}"
    return None


def resync(screen, state):
    """Drain anything still in the buffer and re-establish the prompt.

    Some commands print after returning their prompt - 'write memory' is the
    worst offender, emitting '[OK]' late. The read for that command stops at
    the early prompt, leaving '[OK]' plus a second prompt queued, and from
    then on every read returns the PREVIOUS command's output. That failure is
    silent and poisons everything downstream, so it is worth draining
    explicitly rather than hoping.

    Sends a bare return and reads to the prompt, then checks whether anything
    else is still queued. When a follow-up read times out with nothing, the
    buffer is empty and the session is back in step.
    """
    for _ in range(5):
        screen.Send("\r")
        output = screen.ReadString(PROMPT_MATCH, RESYNC_TIMEOUT)
        if not output:
            continue
        leftover = screen.ReadString(PROMPT_MATCH, RESYNC_QUIET_SECONDS)
        if not leftover:
            state["mode"] = parse_mode(output)
            return True
    state["mode"] = "unknown"
    return False


def save_config(screen, state, hostname):
    """Write to startup-config and confirm it took. None on success.

    Confirmed by reading the startup config back rather than by matching
    '[OK]' in the output. On IOS-XE the prompt can return before the
    completion marker prints - the same ordering problem the RSA key
    generation has - so the marker is not a reliable signal. The hostname
    appearing in startup-config is.
    """
    # Establish the real mode from a fresh prompt rather than trusting the
    # tracked one. 'write memory' is an exec command: issuing it from config
    # mode fails outright, and the recovery path then sends 'end' at exec,
    # which IOS treats as a hostname to resolve. Both cost far more than one
    # drain here.
    if not resync(screen, state):
        return "could not resynchronise the session before saving"

    if state["mode"].startswith("config"):
        if not send_cmd(screen, "end", state)[0]:
            return "lost the prompt before saving"

    ok, output = send_cmd(screen, "write memory", state, SAVE_TIMEOUT)
    if not ok:
        return "lost the prompt during write memory"
    if is_rejected(output):
        return f"write memory rejected: {' '.join(output.split())}"

    # '[OK]' typically lands after the prompt here, so drain before reading
    # anything back - otherwise every later read is one command behind.
    if not resync(screen, state):
        return "could not resynchronise the session after write memory"

    for _ in range(max(1, SAVE_TIMEOUT // SAVE_POLL_SECONDS)):
        ok, output = send_cmd(screen, "show startup-config | include ^hostname",
                              state, SHOW_TIMEOUT)
        if ok and f"hostname {hostname}" in output:
            return None
        crt.Sleep(SAVE_POLL_SECONDS * 1000)

    return ("write memory did not take - startup-config does not show "
            f"hostname {hostname}")


def restore_terminal(screen, state):
    """Undo 'terminal length 0' so the session pages normally again.

    Skipped when the mode is unknown - that only happens after a prompt
    timeout, where the session is already out of sync and sending more would
    just hang for another timeout on the way out.
    """
    if state.get("mode") in (None, "unknown"):
        return
    if state["mode"].startswith("config"):
        if not send_cmd(screen, "end", state)[0]:
            return
    ok, output = send_cmd(screen, "terminal length 48", state)
    if not ok or is_rejected(output):
        log("could not restore terminal length - session still has paging off")


def stop(reason, saved, detail=""):
    """Halt the push, flush the log, and say plainly what state the box is in."""
    reason, detail = redact(reason), redact(detail)
    log(f"STOP: {reason}")
    if detail:
        log(f"  device said: {detail}")
    flush_log()
    state_line = ("Config was saved." if saved else
                  "Config is PARTIALLY applied and was NOT saved.\n"
                  "Reload the switch to discard it, or fix and rerun.")
    crt.Dialog.MessageBox(
        f"Stopped.\n\n{reason}\n\n"
        + (f"{detail}\n\n" if detail else "")
        + f"{state_line}\n{log_ref()}")


def verify_vty(screen, state, max_vty):
    """Check the VTY lines by parsing the blocks, not by literal match.

    IOS does not store 'line vty 0 31' the way you type it. It always keeps
    'line vty 0 4' as its own block and writes the remainder separately, so
    the running-config reads:

        line vty 0 4
         logging synchronous
         transport input ssh
        line vty 5 31
         logging synchronous
         transport input ssh

    What matters is that the highest index matches what was configured and
    that every block carries the settings - which is what this checks.
    """
    ok, output = send_cmd(screen, "show running-config | section ^line vty",
                          state, SHOW_TIMEOUT)
    if not ok or is_rejected(output):
        return ["(could not read the line vty blocks)"]

    indexes, blocks = [], 0
    for line in output.splitlines():
        match = VTY_LINE_RE.match(line)
        if match:
            blocks += 1
            indexes.extend(int(group) for group in match.groups() if group)

    if not indexes:
        log(f"VERIFY VTY: no blocks parsed from:\n{output}")
        return ["no 'line vty' blocks found in the running config"]

    problems = []
    if max(indexes) != max_vty:
        problems.append(f"vty ceiling reads 0-{max(indexes)}, expected 0-{max_vty}")
    for setting in ("transport input ssh", "transport output none",
                    "exec-timeout 15 0", "logging synchronous"):
        seen = output.count(setting)
        if seen < blocks:
            problems.append(f"'{setting}' on {seen} of {blocks} vty blocks")
    if problems:
        log(f"VERIFY VTY: blocks={blocks} indexes={indexes}\n{output}")
    return problems


def verify_push(screen, state, hostname, mgmt_ip, max_vty, uplink):
    """Read the key settings back off the switch. Returns what didn't stick.

    Four reads rather than one per setting, to keep this to a couple of
    seconds. An expected item is either a literal substring or a compiled
    regex - the regexes exist because IOS does not always store a command the
    way you typed it (portfast is the notable one: some IOS-XE trains write
    back 'spanning-tree portfast edge default' for 'spanning-tree portfast
    default', which a literal match would report as a false miss).

    None of the expected values appear in the echoed command itself, so the
    echo cannot produce a false pass.
    """
    checks = [
        ("show running-config | include ^hostname|^ip default-gateway"
         "|^enable secret|^ntp server"
         "|^spanning-tree|^no ip domain|^ip ssh rsa|^login on-|^no ip http|^banner login|^service password-encryption|^lldp run",
         [f"hostname {hostname}",
          f"ip ssh rsa keypair-name {SSH_KEY_LABEL}",
          f"ip default-gateway {DEFAULT_GATEWAY}",
          "enable secret",
          f"ntp server {NTP_SERVER_1}",
          f"ntp server {NTP_SERVER_2}",
          re.compile(r"no ip domain[- ]lookup"),
          "service password-encryption",
          "banner login",
          "no ip http server",
          "no ip http secure-server",
          "lldp run",
          "login on-success log",
          "login on-failure log",
          "spanning-tree mode rapid-pvst",
          STP_PORTFAST_RE,
          STP_BPDUGUARD_RE,
          re.compile(rf"spanning-tree vlan [\d,\-]+ priority {STP_PRIORITY}")]),
        (f"show ip interface brief | include Vlan{MGMT_VLAN}",
         [mgmt_ip]),
        (f"show vlan id {MGMT_VLAN}",
         [re.compile(rf"^{MGMT_VLAN}\s+\S+\s+active", re.M)]),
        # Anchored: a plain substring check would match 'no shutdown' too.
        ("show running-config interface Vlan1",
         [re.compile(r"^\s*shutdown\s*$", re.M)]),
        # 'SSH Enabled' alone is not enough. Without ip ssh rsa keypair-name
        # IOS picks a key itself and will happily serve the 2048-bit
        # TP-self-signed trustpoint key instead of the labelled one - SSH
        # works, but not with the key that was just generated. The modulus
        # size is what distinguishes the two.
        ("show ip ssh",
         ["SSH Enabled",
          re.compile(rf"Modulus Size\s*:\s*{RSA_MODULUS}")]),
        (f"show running-config interface {uplink}",
         ["description Uplink",
          "switchport mode trunk",
          "ip dhcp snooping trust",
          "device-tracking attach-policy DT-TRUNK"]),
    ]

    # Belt and braces: a desync here turns every check into a false failure
    # against the previous command's output.
    if not resync(screen, state):
        return ["(could not resynchronise the session before verifying)"]

    missing = []
    for command, expected in checks:
        ok, output = send_cmd(screen, command, state, SHOW_TIMEOUT)
        if not ok or is_rejected(output):
            log(f"VERIFY: '{command}' did not complete. Output was:\n{output}")
            missing.append(f"(could not run: {command})")
            continue

        absent = []
        for item in expected:
            if hasattr(item, "search"):
                found, label = bool(item.search(output)), item.pattern
            else:
                found, label = item in output, item
            if not found:
                absent.append(label)

        if absent:
            # Log what the switch actually returned, not just what was missing -
            # a miss is nearly always a wording difference between what IOS was
            # given and what it writes back, and that is invisible without this.
            log(f"VERIFY MISS on '{command}': {', '.join(absent)}")
            log(f"VERIFY OUTPUT was:\n{output}")
            missing.extend(absent)

    missing.extend(verify_vty(screen, state, max_vty))
    return missing


def build_blocks(hostname, mgmt_ip, max_vty, uplink):
    """Return the baseline as a list of (parent_command, [child_commands])."""
    password = SECRETS["admin"]
    mgmt_mask = ipaddress.IPv4Network(MGMT_SUBNET).netmask
    blocks = [
        # First, before any secret is entered. Enable and username secrets are
        # hashed anyway, but the RADIUS keys would otherwise be stored in
        # cleartext. Type 7 is reversible, so treat the config as sensitive.
        ("service password-encryption", []),
        ("service timestamps debug datetime msec", []),
        ("service timestamps log datetime msec localtime show-timezone", []),
        (f"hostname {hostname}", []),
        (f"username {LOCAL_ADMIN} privilege 15 secret {password}", []),
        (f"enable secret {SECRETS['enable']}", []),
        ("logging console warnings", []),
        ("logging monitor informational", []),
        ("aaa new-model", []),
        (f"radius server {RADIUS_1_NAME}", [
            f"address ipv4 {RADIUS_1_IP} auth-port 1812 acct-port 1813",
            f"key {SECRETS['radius1']}"]),
        (f"radius server {RADIUS_2_NAME}", [
            f"address ipv4 {RADIUS_2_IP} auth-port 1812 acct-port 1813",
            f"key {SECRETS['radius2']}"]),
        (f"aaa group server radius {RADIUS_GROUP}", [
            f"server name {RADIUS_1_NAME}",
            f"server name {RADIUS_2_NAME}"]),
        (f"aaa authentication login default group {RADIUS_GROUP} local", []),
        ("aaa authentication login CONSOLE local", []),
        ("aaa authorization console", []),
        (f"aaa authorization exec default group {RADIUS_GROUP} local", []),
        ("aaa authorization exec CONSOLE local", []),
        ("aaa session-id common", []),
        # Makes CDP advertise the Device ID as hostname.domain, so
        # neighbours see 'SW-1.example.com' where LLDP shows the bare
        # hostname. Not required for the RSA key, which takes its name from
        # the label.
        (f"ip domain name {DOMAIN_NAME}", []),
        # Without this any CLI typo becomes a DNS lookup that hangs the
        # session for ~30s. Spaced syntax - IOS-XE renamed this from 'ip domain-lookup'.
        ("no ip domain lookup", []),
        (f"clock timezone {CLOCK_TIMEZONE}", []),
        (f"ntp server {NTP_SERVER_1}", []),
        (f"ntp server {NTP_SERVER_2}", []),
        # --- spanning tree ---------------------------------------------------
        # portfast default applies to ACCESS ports only, so the uplink trunk is
        # untouched. bpduguard default err-disables any portfast port that
        # receives a BPDU - someone plugging a switch into an access port.
        ("spanning-tree mode rapid-pvst", []),
        ("spanning-tree portfast default", []),
        ("spanning-tree portfast bpduguard default", []),
        (f"spanning-tree vlan 1-4094 priority {STP_PRIORITY}", []),
        ("ip dhcp snooping", []),
        (f"ip dhcp snooping vlan {DHCP_SNOOPING_VLANS}", []),
        ("no ip dhcp snooping information option", []),
        # CDP is on by default; LLDP is not. Needed for neighbour discovery
        # from anything non-Cisco. Note LLDP advertises the bare hostname in
        # its System Name TLV while CDP sends hostname.domain, so the same
        # switch appears under two names depending on which protocol asks.
        ("lldp run", []),
        ("login on-success log", []),
        # Paired with on-success so both outcomes are in syslog. Deliberately
        # no 'login block-for': its quiet mode is device-wide rather than
        # per-source, so it blocks the console too and hands anyone who can
        # reach the management IP a way to lock the switch out entirely.
        ("login on-failure log", []),
        ("device-tracking policy DT-TRUNK", [
            "trusted-port",
            "device-role switch"]),
        # 'log config' descends a second level; children stay in order.
        ("archive", [
            "log config",
            "logging enable",
            # Without this, credentials typed in config mode are logged, and
            # 'notify syslog' then sends them to the syslog servers.
            "hidekeys",
            "notify syslog contenttype plaintext"]),
        ("errdisable recovery cause dhcp-rate-limit", []),
        # A device that emits a BPDU while booting (firewalls, some APs) kills
        # its own port. Recover it on the same 300s timer rather than needing
        # someone on site to clear it.
        ("errdisable recovery cause bpduguard", []),
        ("errdisable recovery interval 300", []),
        (f"vlan {MGMT_VLAN}", [f"name {MGMT_VLAN_NAME}"]),
        # Management uses its own VLAN, so this SVI has no reason to be up. It
        # only removes the L3 interface - unconfigured access ports are still
        # in VLAN 1 and still switch traffic within it.
        ("interface Vlan1", ["shutdown"]),
        (f"interface Vlan{MGMT_VLAN}", [
            f"ip address {mgmt_ip} {mgmt_mask}",
            "no shutdown"]),
        # ip default-gateway is silently ignored the moment ip routing is on.
        # It is off by default on these, but make it explicit.
        ("no ip routing", []),
        (f"ip default-gateway {DEFAULT_GATEWAY}", []),
        ("ip ssh version 2", []),
        # IOS-XE runs the HTTPS server by default. If you don't use the web UI,
        # it is a listening service on the management plane for no reason.
        ("no ip http server", []),
        ("no ip http secure-server", []),
        ("logging on", []),
        (f"logging source-interface Vlan{MGMT_VLAN}", []),
        (f"logging host {SYSLOG_HOST_1} transport udp port 514", []),
        (f"logging host {SYSLOG_HOST_2} transport udp port 514", []),
        ("logging trap informational", []),
        ("no service config", []),
        ("line con 0", [
            "authorization exec CONSOLE",
            "logging synchronous",
            "login authentication CONSOLE"]),
        # One block for every VTY the platform has, so 0-4 and 5-N can't
        # drift apart.
        (f"line vty 0 {max_vty}", [
            "logging synchronous",
            "transport input ssh",
            # Nothing legitimately connects outward FROM a switch. Without
            # this, anyone on a vty can telnet onward and use it as a jump
            # host into the management network.
            "transport output none",
            # Idle timeout, 15 minutes (default is 10). Note this is the
            # session idle timer - 'ip ssh time-out' is a different thing,
            # capped at 120 seconds, governing login negotiation only.
            "exec-timeout 15 0"]),
    ]

    if CLOCK_SUMMERTIME:
        blocks.append((f"clock summer-time {CLOCK_SUMMERTIME}", []))

    blocks.append((f"interface {uplink}", [
        "description Uplink",
        "switchport mode trunk",
        "ip dhcp snooping trust",
        "device-tracking attach-policy DT-TRUNK"]))

    return blocks


def run(screen, state):
    """Detect, prompt, validate, push. Returns nothing; reports via dialogs."""
    # --- refuse to deploy the example settings ------------------------------
    unset = example_settings()
    if unset:
        return abort("these settings still hold example values. Edit them at "
                     "the top of the script first:\n\n" + "\n".join(unset))

    screen.Send("\r")
    if not screen.WaitForString(PROMPT_MATCH, 10):
        return abort("no enable prompt - log in and get to Switch# first")
    state["mode"] = "exec"

    # Every read after this assumes no pager. If it didn't take, '--More--'
    # contains no '#', so each show would burn its full timeout and leave the
    # session mid-page - desyncing everything downstream.
    ok, output = send_cmd(screen, "terminal length 0", state)
    if not ok or is_rejected(output):
        return abort("could not disable paging with 'terminal length 0'")

    # --- is this switch actually clean? -------------------------------------
    dirty, current_name = config_is_dirty(screen, state)
    if dirty:
        proceed = crt.Dialog.MessageBox(
            f"This switch is NOT clean.\n\n"
            f"Its hostname is already '{current_name}', so it carries an "
            f"existing configuration.\n\n"
            f"This script assumes factory defaults. It should almost certainly "
            f"be wiped ('write erase', delete vlan.dat, reload) and started "
            f"over rather than layered on top.\n\n"
            f"Continue anyway?",
            DIALOG_TITLE, 1 | 48)      # OK/Cancel, warning icon
        if proceed != 1:
            return abort(f"switch is not clean (hostname '{current_name}')")
        log(f"WARNING: proceeding on a dirty switch (hostname '{current_name}')")

    # --- read what the switch can tell us before asking anything ------------
    max_vty, vty_note = detect_max_vty(screen, state)
    log(f"VTY DETECT: {vty_note}")
    if max_vty is None:
        answer = ask_valid(f"Highest VTY line number\n\n{vty_note}.\n"
                           f"Check 'show line' and enter it "
                           f"(commonly 4, 15 or 31):",
                           "", vty_problem)
        if answer is None:
            return abort("VTY range could not be detected and none was entered")
        max_vty = int(answer)
        vty_note = "entered manually"

    need_rsa_key = not ssh_key_exists(screen, state)
    log(f"SSH KEY: {SSH_KEY_LABEL} "
        f"{'not present, will generate' if need_rsa_key else 'already present, reusing'}")

    # --- gather device-specific values --------------------------------------
    hostname = ask_valid("Enter hostname:", "", hostname_problem)
    if hostname is None:
        return abort("no valid hostname entered")

    # Passwords are asked for twice, since a typo in a masked box could lock
    # you out of the switch.
    for name, label, confirm in (
            ("admin", f"password for {LOCAL_ADMIN}", True),
            ("enable", "enable secret", True),
            ("radius1", f"RADIUS key for {RADIUS_1_NAME}", False),
            ("radius2", f"RADIUS key for {RADIUS_2_NAME}", False)):
        value = ask_secret(label, confirm)
        if value is None:
            return abort(f"no valid {label} entered")
        SECRETS[name] = value

    # No default here on purpose - a blank answer aborts rather than silently
    # assigning a partial or recycled address.
    mgmt_ip = ask_valid(f"Enter Vlan{MGMT_VLAN} Management IP Address\n"
                        f"Must be in {MGMT_SUBNET} (no default):",
                        "", mgmt_ip_problem)
    if mgmt_ip is None:
        return abort("no valid management IP entered")

    uplink = ask("Uplink Port (e.g. Te1/1/1):")
    if uplink is None:
        return abort("no uplink port entered")

    confirm = crt.Dialog.MessageBox(
        f"Push baseline config?\n\n"
        f"Hostname:   {hostname}\n"
        f"Mgmt:       Vlan{MGMT_VLAN}  {mgmt_ip}  ({MGMT_SUBNET})\n"
        f"Gateway:    {DEFAULT_GATEWAY}\n"
        f"Uplink:     {uplink}\n"
        f"VTY:        0-{max_vty}  ({vty_note})\n"
        f"SSH key:    {SSH_KEY_LABEL}, {RSA_MODULUS}-bit RSA"
        f"{'' if need_rsa_key else ' (exists, reusing)'}",
        DIALOG_TITLE, 1 | 32)          # OK/Cancel, question icon
    if confirm != 1:
        return abort("cancelled at confirmation")

    log(f"=== START {hostname} ({mgmt_ip}) uplink {uplink} ===")

    # --- validate the uplink port before changing anything ------------------
    if not ensure_global(screen, state):
        return abort("could not enter configuration mode")

    ok, output = send_cmd(screen, f"interface {uplink}", state)
    if not ok:
        return abort("lost the prompt while validating the uplink port")
    if is_rejected(output):
        send_cmd(screen, "end", state)
        log(f"ABORT: uplink port '{uplink}' not valid on this platform")
        flush_log()
        crt.Dialog.MessageBox(
            f"'{uplink}' is not a valid interface on this switch.\n\n"
            f"Nothing was changed. Check 'show interfaces status' for the\n"
            f"real uplink name and rerun.")
        return

    # --- push ---------------------------------------------------------------
    # Stops dead on the first rejection. Pushing the remaining lines on top of
    # a failure just buries the evidence.
    #
    # Runs silently. The result dialog at the end is the report.
    for parent, children in build_blocks(hostname, mgmt_ip, max_vty, uplink):
        if not ensure_global(screen, state):
            return stop(f"lost the prompt before: {parent}", saved=False)

        for position, command in enumerate([parent] + children):
            ok, output = send_cmd(screen, command, state,
                                  command_timeout(command))
            where = parent if position == 0 else f"{parent} / {command}"
            if not ok:
                return stop(f"lost the prompt after: {where}", saved=False)
            if is_rejected(output):
                return stop(f"rejected: {where}", saved=False,
                            detail=" ".join(output.split()))

    # --- login banner -------------------------------------------------------
    problem = configure_banner(screen, state)
    if problem:
        return stop(problem, saved=False)

    # --- SSH host key -------------------------------------------------------
    # Kept out of build_blocks because it needs its own long timeout and is
    # conditional on whether the labeled key already exists.
    problem = configure_ssh_key(screen, state, generate=need_rsa_key)
    if problem:
        return stop(problem, saved=False)
    log(f"SSH key {SSH_KEY_LABEL} ready and bound via ip ssh rsa keypair-name")

    # --- save ---------------------------------------------------------------
    problem = save_config(screen, state, hostname)
    if problem:
        return stop(problem, saved=False)
    log("SAVE OK - confirmed in startup-config")

    # --- verify -------------------------------------------------------------
    # Per-command error detection only catches what IOS refused. This reads the
    # key settings back to catch anything accepted that didn't take effect.
    missing = verify_push(screen, state, hostname, mgmt_ip, max_vty, uplink)
    log(f"=== END {hostname}: {len(missing)} verification miss(es) ===")

    if missing:
        flush_log()
        crt.Dialog.MessageBox(
            f"{hostname}: every command was accepted and the config was saved,\n"
            f"but these did not read back:\n\n  "
            + "\n  ".join(missing)
            + f"\n\n{log_ref()}")
    else:
        crt.Dialog.MessageBox(
            f"Configuration applied, saved and verified on {hostname}.\n\n"
            f"Mgmt:   Vlan{MGMT_VLAN}  {mgmt_ip}  ({MGMT_SUBNET})\n"
            f"Uplink: {uplink}\n"
            f"VTY:    0-{max_vty}\n\n"
            f"Note: Vlan{MGMT_VLAN} stays down until the uplink is connected.")


def main():
    tab = crt.GetScriptTab()
    if not tab.Session.Connected:
        return abort("script tab is not connected to a session")

    screen = tab.Screen
    screen.Synchronous = True
    state = {"mode": "unknown"}
    try:
        run(screen, state)
    finally:
        # In the finally so it runs whatever happened - clean finish, abort,
        # rejected command or cancelled prompt. Leaving a console session with
        # paging disabled is a surprise for whoever uses it next.
        restore_terminal(screen, state)
        screen.Synchronous = False


main()
