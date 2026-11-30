import json
import re
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from driver import client, credenza, subtest
    from helpers import Account, assert_client_address_absent, concierge_admin, ergo_api, irc, irc_command, register

alice: Account = {"account": "alice", "password": "correct-horse"}
bob: Account = {"account": "bob", "password": "battery-staple"}
carol: Account = {"account": "carol", "password": "tr0ub4dor-and-3"}

with subtest("ergo serves IRC over TLS on 6697 with irc.weblounge.org's certificate"):
    credenza.wait_for_unit("ergochat.service")
    credenza.wait_for_open_port(6697)
    names = client.succeed(
        "openssl s_client -connect credenza:6697 -servername irc.weblounge.org </dev/null 2>/dev/null"
        " | openssl x509 -noout -ext subjectAltName"
    )
    assert "DNS:irc.weblounge.org" in names, names

with subtest("a renewed certificate reaches ergo on reload, without a restart"):
    fingerprint = "openssl s_client -connect credenza:6697 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint"
    before = client.succeed(fingerprint)
    pid = credenza.succeed("systemctl show -P MainPID ergochat")
    credenza.succeed("systemctl restart acme-irc.weblounge.org.service")
    credenza.succeed("systemctl try-reload-or-restart ergochat")
    client.wait_until_succeeds(f"{fingerprint} | grep -vqF '{before.strip()}'", timeout=10)
    assert credenza.succeed("systemctl show -P MainPID ergochat") == pid

with subtest("ergo's API answers the generated token"):
    body, status = ergo_api("status")
    assert status == "200" and '"success":true' in body, (status, body)

with subtest("the secrets in RAM outlive the secrets service stopping, as a deploy may, and concierge reaches ergo"):
    in_ram = "cat /run/weblounge-secrets/ergo-api-token /run/weblounge-secrets/oauth-introspection-secret"
    before = credenza.succeed(in_ram)
    credenza.succeed("systemctl stop weblounge-secrets")
    credenza.succeed("systemctl start ergochat concierge")
    assert credenza.succeed(in_ram) == before
    credenza.wait_for_open_port(8089)
    assert "ergo: http://127.0.0.1:8089/ answers" in concierge_admin("status")

with subtest("an account created through the API logs in over TLS with SASL"):
    body = register(**alice)
    assert '"success":true' in body, body
    session = irc(**alice)
    assert " 903 " in session and " 001 alice " in session, session

with subtest("ergo hashes passwords with bcrypt at cost 12"):
    # base64 of "$2a$12$", the start of the stored hash.
    credenza.wait_until_succeeds('grep -q \'"PassphraseHash":"JDJhJDEyJ\' /var/lib/ergo/ircd.db', timeout=10)

with subtest("ISUPPORT tells clients where to upload, under the token they read and the draft's"):
    advertised = re.findall(r" 005 alice .*", session)
    tokens = dict(token.split("=", 1) for line in advertised for token in line.split() if "FILEHOST=" in token)
    endpoint = "https://files.weblounge.org/upload"
    assert tokens == {"soju.im/FILEHOST": endpoint, "draft/FILEHOST": endpoint}, advertised

with subtest("logging in shows weblounge's MOTD"):
    assert ":- Pull up a chair and make yourself at home." in session, session

with subtest("clients on credenza reach ergo by its public name over loopback"):
    assert credenza.succeed("getent hosts irc.weblounge.org").split()[0] == "127.0.0.1"
    session = credenza.succeed(irc_command(host="irc.weblounge.org", **alice))
    assert " 001 alice " in session, session

with subtest("logging in joins #lounge"):
    assert re.search(r"^:alice!\S+ JOIN #lounge", session, re.M), session

with subtest("members stay in their channels, away, after disconnecting"):
    register(**bob)
    seen = irc("NAMES #lounge", "WHOIS alice", **bob)
    assert re.search(r" 353 bob = #lounge :.*\balice\b", seen), seen
    assert " 301 bob alice " in seen, seen

with subtest("members may delete their own messages from history"):
    reply = irc("PRIVMSG HistServ :DELETE #lounge no-such-message", **alice)
    assert "NOTICE alice :Message not found" in reply, reply

with subtest("ergo advertises web push for mobile clients"):
    assert "VAPID=" in session, session

with subtest("the API changes a member's password, and only the new one logs in"):
    register(**carol)
    renewed: Account = {**carol, "password": "a-longer-generated-one"}
    body, _ = ergo_api("ns/passwd", accountName=carol["account"], passphrase=renewed["password"])
    assert json.loads(body)["success"], body
    client.fail(irc_command(**carol))
    renewed_session = irc(**renewed)
    assert " 903 " in renewed_session, renewed_session

with subtest("a member whose stored always-on and auto-away are off still stays in their channels, away"):
    body, _ = ergo_api("ns/saset", accountName=carol["account"], alwaysOn="off", autoAway="off")
    settings = json.loads(body)
    assert (settings["alwaysOn"], settings["autoAway"]) == ("off", "off"), body
    credenza.succeed("systemctl restart ergochat")
    credenza.wait_for_open_port(6697)
    seen = irc("NAMES #lounge", "WHOIS carol", **bob)
    assert re.search(r" 353 bob = #lounge :.*\bcarol\b", seen), seen
    assert " 301 bob carol " in seen, seen

with subtest("every member's host shows as weblounge alone, so it can't lead back to an address"):
    whois = irc("WHOIS alice", "WHOIS carol", **renewed)
    hosts = dict(re.findall(r" 311 carol (\S+) \S+ (\S+) ", whois))
    assert hosts == {"alice": "weblounge", "carol": "weblounge"}, whois

with subtest("a client that drops its connection mid-burst leaves no address in Ergo's log"):
    # Fakelag holds the rest of the burst's replies until after the reset, so Ergo's next write fails.
    irc(*["PING burst"] * 20, close="reset", **renewed)
    # Carol is always-on, so auto-away marks her away once Ergo gives up on the connection.
    whois_carol = irc_command("WHOIS carol", **alice)
    client.wait_until_succeeds(f"{whois_carol} | grep ' 301 alice carol ' >/dev/null", timeout=60)
    assert_client_address_absent("journalctl -u ergochat")

with subtest("a member may keep push subscriptions on ten devices, and no more"):
    keys = (
        "p256dh=BB-oXlVJ4NSC4u0q_xDR-sBNQvDtdOQkBoiAHSGfdjMYGgisDueQhqo_qJPXT9ZdtR6nxu40lmMYe5SfMkDfK6g;"
        "auth=saK8t84e6IvjXtf1fv0KIg"
    )
    devices = [f"https://push.test/device-{n}" for n in range(11)]
    replies = irc(*[f"WEBPUSH REGISTER {device} {keys}" for device in devices], **alice)
    registered = re.findall(r" WEBPUSH REGISTER (\S+) ", replies)
    assert registered == devices[:10], replies
    assert f"FAIL WEBPUSH MAX_REGISTRATIONS REGISTER {devices[10]} " in replies, replies

with subtest("a member's weblounge.org/ metadata reaches only their own connections"):
    notify = "weblounge.org/notify"

    def listen(log: str, account: Account) -> None:
        """A connection that subscribes to notify and url and records what Ergo sends it."""
        commands = ["CAP REQ draft/metadata-2", f"METADATA * SUB {notify} url"]
        client.succeed(f"{irc_command(*commands, linger='60', **account)} >{log} 2>&1 &")
        name = account["account"]
        client.wait_until_succeeds(f"grep -q ' 770 {name} ' {log}", timeout=30)

    listen("/tmp/alice-tablet.log", alice)
    listen("/tmp/bob.log", bob)
    owned = irc(
        f"METADATA * SET {notify} highlights-only",
        "METADATA * SET url https://example.com",
        f"METADATA * GET {notify}",
        **alice,
    )
    assert re.search(rf" 761 alice alice {notify} private :?highlights-only$", owned, re.M), owned

    seen = irc(f"METADATA alice GET {notify} url", "METADATA alice LIST", **bob)
    assert f"FAIL METADATA KEY_NO_PERMISSION alice {notify} " in seen, seen
    assert "highlights-only" not in seen, seen
    assert re.search(r" 761 bob alice url \* :?https://example.com$", seen, re.M), seen

    tablet_line = f" 761 \\* alice {notify} private :?highlights-only$"
    client.wait_until_succeeds(f"grep -Eq '{tablet_line}' /tmp/alice-tablet.log", timeout=30)
    # Ergo sends bob alice's changes in order, so a leaked notify would come before url.
    client.wait_until_succeeds("grep -q ' 761 \\* alice url ' /tmp/bob.log", timeout=30)
    assert "highlights-only" not in client.succeed("cat /tmp/bob.log")

dora: Account = {"account": "dora", "password": "a-quiet-corner"}
pushes_log = "/var/log/nginx/pushes.log"


def pushes_to_dora() -> int:
    return int(client.succeed(f"grep -c 'POST /dora ' {pushes_log} || true"))


def assert_pushes_to_dora(expected: int) -> None:
    """Waits for dora's phone to have had expected pushes in all, then makes sure no more follow."""
    client.wait_until_succeeds(f"test $(grep -c 'POST /dora ' {pushes_log}) -ge {expected}", timeout=60)
    time.sleep(3)
    assert pushes_to_dora() == expected, client.succeed(f"cat {pushes_log}")


def set_doras_rules(value: str) -> None:
    reply = irc(f"METADATA * SET {notify} :{value}", **dora)
    assert re.search(rf" 761 dora dora {notify} private :?{re.escape(value)}$", reply, re.M), reply


def bob_says(*lines: str) -> None:
    irc(*[f"PRIVMSG {line}" for line in lines], **bob)


with subtest("ISUPPORT tells clients that Ergo pushes by their notification rules, every message by default"):
    register(**dora)
    session = irc("JOIN #den", f"WEBPUSH REGISTER https://push.test/dora {keys}", **dora)
    assert re.search(r" 005 dora .*\bweblounge\.org/NOTIFY=1,a\b", session), session
    assert " WEBPUSH REGISTER https://push.test/dora " in session, session
    irc("JOIN #den", **bob)

with subtest("registering a device pings it once"):
    assert_pushes_to_dora(1)

with subtest("with no rules, a member's devices hear of every line in their channels, and of DMs"):
    bob_says("#lounge :anyone around?")
    assert_pushes_to_dora(2)
    bob_says("dora :hi dora")
    assert_pushes_to_dora(3)

with subtest("a muted channel's chatter doesn't push, but a mention there does"):
    set_doras_rules("1 q=#lounge")
    bob_says("#lounge :just chatting")
    assert_pushes_to_dora(3)
    bob_says("#lounge :dora: are you around?")
    assert_pushes_to_dora(4)

with subtest("a muted DM doesn't push"):
    set_doras_rules("1 q=bob")
    bob_says("dora :psst")
    assert_pushes_to_dora(4)

with subtest("on mentions only, chatter doesn't push, but mentions and DMs do"):
    set_doras_rules("1 l=m")
    bob_says("#den :chatter")
    assert_pushes_to_dora(4)
    bob_says("#den :dora: a mention")
    assert_pushes_to_dora(5)
    bob_says("dora :a DM")
    assert_pushes_to_dora(6)

silenced_by_nothing = ["dora :hello?", "#lounge :dora: hello?"]

with subtest("nothing silences DMs and mentions, while a channel on every still pushes its chatter"):
    set_doras_rules("1 l=n a=#den")
    bob_says(*silenced_by_nothing)
    assert_pushes_to_dora(6)
    bob_says("#den :den chatter")
    assert_pushes_to_dora(7)

with subtest("a member's rules still apply after Ergo restarts"):
    credenza.succeed("systemctl restart ergochat")
    credenza.wait_for_open_port(6697)
    bob_says(*silenced_by_nothing)
    assert_pushes_to_dora(7)
    bob_says("#den :den chatter")
    assert_pushes_to_dora(8)

with subtest("rules in a format Ergo doesn't know fall back to every message"):
    set_doras_rules("2 l=n")
    bob_says("#lounge :chatter")
    assert_pushes_to_dora(9)

with subtest("on mentions only, a name inside a longer word or a URL isn't a mention, but one after it is"):
    set_doras_rules("1 l=m")
    bob_says("#den :doradora, what a word", "#den :see https://example.com/doradora")
    assert_pushes_to_dora(9)
    bob_says("#den :not doradora: you, dora")
    assert_pushes_to_dora(10)

with subtest("a burst a stalled push service can't keep up with logs the dropped pushes once, naming the member"):
    erin: Account = {"account": "erin", "password": "a-busy-channel"}
    register(**erin)
    irc("JOIN #burst", f"WEBPUSH REGISTER https://push.test/erin {keys}", **erin)
    client.wait_until_succeeds(f"grep -q 'POST /erin ' {pushes_log}", timeout=60)
    irc("JOIN #burst", **bob)
    # A stopped nginx still accepts connections, so each push hangs until Ergo's timeout.
    client.succeed("systemctl kill --signal=STOP nginx")
    bob_says(*[f"#burst :line {n}" for n in range(30)])
    dropped = "journalctl -u ergochat -o cat | grep -c 'push queue full, dropped push for account : erin : '"
    credenza.wait_until_succeeds(dropped, timeout=60)
    assert credenza.succeed(dropped).strip() == "1", credenza.succeed("journalctl -u ergochat -o cat | grep webpush")
    client.succeed("systemctl kill --signal=CONT nginx")
