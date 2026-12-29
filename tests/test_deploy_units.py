"""Guards for the systemd units the installer generates INLINE.

`deploy/install_opt_shortlist.sh` does not read `deploy/*.service` (except the static
`shortlist-bot.service`) — it writes each unit from a heredoc, so a `[Service]` setting
must go in the heredoc to take effect. These tests pin the failure-alert wiring and
exercise the alert script itself.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "deploy" / "install_opt_shortlist.sh"
ALERT_SH = REPO / "deploy" / "shortlist-alert-failure.sh"

ONFAILURE = "OnFailure=shortlist-alert-failure@%n.service"


def _heredoc(unit_name: str) -> str:
    """The body the installer writes to $UNIT_DIR/<unit_name>."""
    text = INSTALLER.read_text()
    pat = re.compile(
        r'cat > "\$UNIT_DIR/' + re.escape(unit_name) + r'" <<\'?UNIT\'?\n(.*?)\nUNIT\n',
        re.DOTALL,
    )
    m = pat.search(text)
    assert m, f"installer no longer generates {unit_name} via a UNIT heredoc"
    return m.group(1)


def _unit_sections(body: str) -> dict[str, list[str]]:
    """Map each [Section] header in a unit body to its directive lines."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for ln in body.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            current = s[1:-1]
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(s)
    return sections


def test_the_scheduled_route_wires_the_failure_alert() -> None:
    """A crash on the timer must page, not sit silently in the journal.

    systemd honours OnFailure= only in [Unit]; elsewhere it is ignored with a journal warning.
    """
    sections = _unit_sections(_heredoc("shortlist-accumulate.service"))
    assert ONFAILURE in sections.get("Unit", [])





def test_inplace_run_skips_rsync_instead_of_silent_noop() -> None:
    """SRC == DEST (e.g. running the installer FROM /opt/shortlist per the documented
    `cd /opt/shortlist && sudo git pull && sudo bash deploy/install_opt_shortlist.sh`
    recipe) must not silently rsync the tree onto itself and report success. It must also
    not hard-refuse, since that recipe is the documented happy path. The installer must
    detect the in-place case, print a loud notice, and skip the rsync call.
    """
    text = INSTALLER.read_text()
    # Canonical comparison, resolved before any mutation (mkdir/rsync/venv build).
    assert re.search(r'^SRC_REAL=.*readlink -f "\$SRC"', text, re.MULTILINE)
    assert re.search(r'^DEST_REAL=.*readlink -f "\$DEST"', text, re.MULTILINE)
    mkdir_pos = text.index('mkdir -p "$DEST"')
    real_pos = text.index("SRC_REAL=")
    assert real_pos < mkdir_pos, "SRC/DEST comparison must happen before any mutation"

    inplace_check_pos = text.index('if [[ "$SRC_REAL" == "$DEST_REAL" ]]')
    assert inplace_check_pos < mkdir_pos

    # The rsync call itself must be conditional on the in-place flag, not unconditional:
    # it must sit between the INPLACE guard and the post-sync chown that follows the fi.
    rsync_pos = text.index("rsync -a \\")
    guard_pos = text.index("if [[ $INPLACE -eq 1 ]]")
    post_sync_chown_pos = text.index('chown -R "$RUN_USER:$RUN_GROUP" "$DEST"')
    assert guard_pos < rsync_pos < post_sync_chown_pos
    assert "skipping rsync" in text


def test_smoke_test_is_read_only() -> None:
    """A smoke test that writes to state/ pollutes live data on every deploy."""
    assert "'./.venv/bin/shortlist' --demo" in INSTALLER.read_text()


def test_smoke_test_failure_aborts_with_a_labelled_block() -> None:
    """A failing smoke test must abort the deploy (never restart the bot onto code that
    cannot even run `--demo`) and print the captured output under a label, not leak bare
    stderr out of a nested `sudo bash -lc`.
    """
    text = INSTALLER.read_text()
    assert 'if ! _smoke_out="$(' in text
    assert "SMOKE TEST FAILED" in text
    smoke_pos = text.index("SMOKE TEST FAILED")
    units_pos = text.index('echo "==> 5/6  Install systemd units"')
    restart_pos = text.index("systemctl try-restart shortlist-bot.service")
    assert smoke_pos < units_pos < restart_pos


def _trap_block() -> str:
    """The failure-reporting trap the installer arms before it touches $DEST."""
    text = INSTALLER.read_text()
    start = text.index('STAGE="startup"')
    end = text.index("trap _on_exit EXIT") + len("trap _on_exit EXIT")
    return text[start:end]


def _run_trap(tmp_path: Path, tail: str) -> tuple[int, str]:
    script = tmp_path / "trap.sh"
    script.write_text(
        "set -euo pipefail\nDEST=/opt/shortlist\n" + _trap_block() + "\n" + tail
    )
    proc = subprocess.run(["bash", str(script)], capture_output=True, text=True)
    return proc.returncode, proc.stderr


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_failed_deploy_names_the_stage_and_the_half_applied_state(tmp_path: Path) -> None:
    """Aborting mid-deploy is correct (the running bot keeps its old in-memory code), but
    it must not be silent: the bot restarts by itself, so the next
    crash or reboot starts the bot on the untested tree left on disk.
    """
    rc, err = _run_trap(
        tmp_path,
        'STAGE="3/6 build the venv (uv sync)"\nDEST_MUTATED=1\n(exit 3)\necho UNREACHABLE\n',
    )
    assert rc == 3, "the trap must preserve the failing command's exit status"
    assert "UNREACHABLE" not in err
    assert "DEPLOY FAILED" in err
    assert "3/6 build the venv" in err
    assert "WAS ALREADY MODIFIED" in err
    assert "Restart=always" in err


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_failure_before_any_mutation_says_so(tmp_path: Path) -> None:
    """A pre-flight failure leaves $DEST untouched — do not send the operator hunting for
    a rollback that is not needed.
    """
    rc, err = _run_trap(tmp_path, 'STAGE="1/6 create $DEST"\n(exit 7)\n')
    assert rc == 7
    assert "was not modified" in err
    assert "WAS ALREADY MODIFIED" not in err


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_successful_run_prints_no_failure_banner(tmp_path: Path) -> None:
    rc, err = _run_trap(tmp_path, 'DEST_MUTATED=1\necho done\nexit 0\n')
    assert rc == 0
    assert "DEPLOY FAILED" not in err


def _accumulate_block() -> str:
    text = INSTALLER.read_text()
    start = text.index("ACCUM_SVC=")
    return text[start : text.index('STAGE="6/6', start)]


def _run_accumulate(
    tmp_path: Path, *, enabled: bool, prior_unit: str | None = None, opt_in: bool = False
) -> Path | None:
    """Run the installer's accumulate block against a stub systemctl that reports the timer
    as `enabled`; return the written service unit, or None if none was written."""
    bin_dir, unit_dir = tmp_path / "bin", tmp_path / "units"
    bin_dir.mkdir()
    unit_dir.mkdir()
    stub = bin_dir / "systemctl"
    stub.write_text(f'#!/bin/bash\n[[ "$1" == is-enabled ]] && exit {0 if enabled else 1}\nexit 0\n')
    stub.chmod(0o755)
    svc = unit_dir / "shortlist-accumulate.service"
    if prior_unit is not None:
        svc.write_text(prior_unit)
    script = tmp_path / "accum.sh"
    script.write_text(
        "set -euo pipefail\nDEST=/opt/shortlist\nRUN_USER=u\nRUN_GROUP=g\nRUN_HOME=/h\n"
        f"UNIT_DIR={unit_dir}\n" + _accumulate_block()
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("SHORTLIST_ACCUMULATE")}
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    if opt_in:
        env["SHORTLIST_ACCUMULATE"] = "1"
    proc = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stderr
    return svc if svc.exists() else None


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_accumulate_stays_off_on_a_fresh_install(tmp_path: Path) -> None:
    """Off by default: each run spends FMP calls the bot shares."""
    assert _run_accumulate(tmp_path, enabled=False) is None


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_opt_in_writes_the_unit_at_the_default_root(tmp_path: Path) -> None:
    svc = _run_accumulate(tmp_path, enabled=False, opt_in=True)
    assert svc is not None
    assert "--root /opt/shortlist/state/snapshots " in svc.read_text()


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_plain_deploy_refreshes_an_enabled_unit_and_keeps_its_root(tmp_path: Path) -> None:
    """A deploy without SHORTLIST_ACCUMULATE=1 must not leave the timer on stale flags."""
    old = "ExecStart=/x/shortlist-accumulate run --root /data/snaps --sources fmp\n"
    svc = _run_accumulate(tmp_path, enabled=True, prior_unit=old)
    assert svc is not None
    body = svc.read_text()
    assert "--sources yahoo,fmp,finnhub,edgar" in body
    assert "--root /data/snaps " in body


def test_installer_generates_the_alert_template() -> None:
    body = _heredoc("shortlist-alert-failure@.service")
    # %i carries the failing unit name; the script is the deployed copy, not the source tree.
    assert "shortlist-alert-failure.sh %i" in body
    assert "/deploy/shortlist-alert-failure.sh" in body


def test_alert_template_does_not_page_itself() -> None:
    """An OnFailure= on the alert unit would recurse when Telegram is unreachable."""
    body = _heredoc("shortlist-alert-failure@.service")
    directives = [ln for ln in body.splitlines() if not ln.lstrip().startswith("#")]
    assert not any(ln.startswith("OnFailure=") for ln in directives)


def test_alert_script_is_executable() -> None:
    assert ALERT_SH.stat().st_mode & stat.S_IXUSR, "alert script must ship executable"


def _run_alert(tmp_path: Path, env_body: str, journal: str) -> tuple[int, str, str]:
    """Run the alert script with journalctl/systemctl/curl stubbed onto PATH.

    The curl stub records the payload it was handed instead of sending it.
    """
    bindir = tmp_path / "bin"
    bindir.mkdir()
    captured = tmp_path / "payload.txt"

    (bindir / "journalctl").write_text(f"#!/bin/sh\ncat <<'EOF'\n{journal}\nEOF\n")
    (bindir / "systemctl").write_text("#!/bin/sh\necho stub\n")
    # curl gets the text on stdin via --data-urlencode text@-
    (bindir / "curl").write_text(
        f'#!/bin/sh\ncat > "{captured}"\nfor a in "$@"; do echo "$a" >> "{captured}.args"; done\n'
    )
    for f in bindir.iterdir():
        f.chmod(0o755)

    env_file = tmp_path / "env"
    env_file.write_text(env_body)

    env = dict(os.environ)
    # Hermetic: another test (or conftest's load_env) may have put the real TELEGRAM_*
    # into os.environ, which the script would then inherit — the no-credentials case
    # would silently pass credentials through and this suite would send a live message.
    for leaked in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        env.pop(leaked, None)
    env["PATH"] = f"{bindir}:{env['PATH']}"
    env["SHORTLIST_ENV_FILE"] = str(env_file)
    proc = subprocess.run(
        ["bash", str(ALERT_SH), "shortlist-accumulate.service"],
        capture_output=True, text=True, env=env, cwd=tmp_path,
    )
    payload = captured.read_text() if captured.exists() else ""
    return proc.returncode, payload, proc.stderr


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_alert_script_reads_export_prefixed_env(tmp_path: Path) -> None:
    """This repo's .env uses `export KEY=` lines — systemd EnvironmentFile= cannot parse
    them (it reads a var literally named "export KEY"), which is why the script sources it.
    """
    rc, payload, _ = _run_alert(
        tmp_path,
        "export TELEGRAM_BOT_TOKEN=123456789:AAtesttoken\nexport TELEGRAM_CHAT_ID=42\n",
        "accumulate crashed",
    )
    assert rc == 0
    assert "accumulate crashed" in payload
    assert "shortlist-accumulate.service failed" in payload


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_alert_script_redacts_secrets_before_telegram(tmp_path: Path) -> None:
    """CLAUDE.md: anything that may embed a request URL is redacted before it leaves the
    box. The journal carries FMP/Finnhub URLs with the key as a query param.
    """
    journal = (
        "httpx.HTTPError: GET https://financialmodelingprep.com/stable/ratios-ttm"
        "?symbol=AAPL&apikey=SUPERSECRETKEY123 -> 429\n"
        "finnhub: https://finnhub.io/api/v1/quote?symbol=X&token=FINNHUBSECRET failed\n"
    )
    rc, payload, _ = _run_alert(
        tmp_path,
        "export TELEGRAM_BOT_TOKEN=123456789:AAtesttoken\nexport TELEGRAM_CHAT_ID=42\n",
        journal,
    )
    assert rc == 0
    assert "SUPERSECRETKEY123" not in payload
    assert "FINNHUBSECRET" not in payload
    assert "apikey=REDACTED" in payload
    assert "token=REDACTED" in payload


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_alert_script_exits_zero_without_credentials(tmp_path: Path) -> None:
    """A failed alert must never cascade — it is itself invoked from an OnFailure= hook."""
    rc, payload, stderr = _run_alert(tmp_path, "# no creds here\n", "boom")
    assert rc == 0
    assert payload == ""
    assert "missing telegram env vars" in stderr


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_alert_script_clamps_oversize_journal(tmp_path: Path) -> None:
    """Telegram 400-rejects payloads over 4096 chars."""
    rc, payload, _ = _run_alert(
        tmp_path,
        "export TELEGRAM_BOT_TOKEN=123456789:AAtesttoken\nexport TELEGRAM_CHAT_ID=42\n",
        "x" * 20000,
    )
    assert rc == 0
    assert 0 < len(payload.encode()) <= 3900


def test_the_earnings_pull_and_the_prune_cannot_fail_the_capture() -> None:
    lines = _unit_sections(_heredoc("shortlist-accumulate.service"))["Service"]
    starts = [ln for ln in lines if ln.startswith("ExecStart=")]
    assert "av-earnings" in starts[0] and starts[0].startswith("ExecStart=-")
    assert starts[1].endswith("prune-cache") and starts[1].startswith("ExecStart=-")
    assert " run " in starts[2]
    assert "check-sources --root $ACCUM_ROOT" in starts[3] and starts[3].startswith("ExecStart=-")


def test_the_forecast_panel_has_its_own_unit_and_timer() -> None:
    svc = _unit_sections(_heredoc("shortlist-forecast.service"))
    assert ONFAILURE in svc["Unit"]
    service = svc["Service"]
    assert "Type=oneshot" in service and "TimeoutStartSec=3600" in service
    assert any(s.startswith("MemoryMax=") for s in service)
    assert "ExecStart=$DEST/.venv/bin/shortlist-forecast run" in service
    assert "WorkingDirectory=$DEST" in service and "Environment=HOME=$RUN_HOME" in service
    timer = _unit_sections(_heredoc("shortlist-forecast.timer"))["Timer"]
    assert "OnCalendar=*-*-* 19:00:00 UTC" in timer and "Persistent=true" in timer
    text = INSTALLER.read_text()
    assert "systemctl enable --now shortlist-forecast.timer" in text
    assert "shortlist-forecast" not in _heredoc("shortlist-accumulate.service")


def test_the_world_data_job_starts_after_the_capture_and_alerts() -> None:
    svc = _unit_sections(_heredoc("shortlist-world.service"))
    assert ONFAILURE in svc["Unit"]
    assert "ExecStart=$DEST/.venv/bin/shortlist-world run" in svc["Service"]
    timer = _unit_sections(_heredoc("shortlist-world.timer"))["Timer"]
    assert "OnCalendar=*-*-* 22:35:00 UTC" in timer and "Persistent=true" in timer
    assert "shortlist-world.timer" in next(
        ln for ln in INSTALLER.read_text().splitlines() if ln.startswith("systemctl enable --now shortlist-f"))


def test_the_updater_can_restart_the_bot_without_root() -> None:
    """The updater only stops the bot process, so systemd must start the bot after a clean stop."""
    text = INSTALLER.read_text()
    drop_in = _heredoc("shortlist-bot.service.d/10-shortlist.conf")
    assert "Restart=always" in drop_in and "OOMPolicy=continue" in drop_in
    service = _unit_sections(_heredoc("shortlist-update.service"))
    assert "User=$RUN_USER" in service["Service"] and ONFAILURE in service["Unit"]
    assert "ExecStart=$DEST/.venv/bin/shortlist-update" in service["Service"]
    timer = _unit_sections(_heredoc("shortlist-update.timer"))["Timer"]
    assert timer == ["OnCalendar=*-*-* 00..18,20,22,23:00/10:00 UTC"]      # not at 19:00 and 21:30
    written = text.index("10-shortlist.conf")
    assert written < text.index("systemctl daemon-reload", written) < text.index("shortlist-update.timer\n\n", written)
