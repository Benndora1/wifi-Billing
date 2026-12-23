"""M19.3 Stage A tests: FreeRADIUS authorize-order invariant & RFC 5176 CoA/Disconnect hardening."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.integrations.radius.coa import (
    ALLOWED_COA_ATTRIBUTES,
    CoaChangeRequest,
    CoaDisconnectRequest,
    RadclientCoaAdapter,
    validate_coa_target_ip,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_freeradius_default_site_runs_pap_after_sql() -> None:
    """In FreeRADIUS 3.2, `pap` MUST run after `sql` in `authorize {}` for Cleartext-Password."""
    site_default = (
        REPO_ROOT / "infrastructure" / "freeradius" / "sites-available" / "default"
    ).read_text(encoding="utf-8")
    authz_block = site_default.split("authorize {", 1)[1].split("}", 1)[0]
    tokens = [line.strip() for line in authz_block.splitlines() if line.strip()]
    assert "sql" in tokens
    assert "pap" in tokens
    assert tokens.index("sql") < tokens.index("pap")
    assert tokens.index("expiration") < tokens.index("pap")


def test_coa_target_ip_validation_fail_closed() -> None:
    assert validate_coa_target_ip(
        nas_ip_address="8.8.8.8", allowed_cidrs=["10.0.0.0/8"]
    ) == (False, "public_coa_target_forbidden")
    assert validate_coa_target_ip(
        nas_ip_address="127.0.0.1", allowed_cidrs=["127.0.0.0/8"]
    ) == (False, "disallowed_nas_ip_scope")
    assert validate_coa_target_ip(
        nas_ip_address="10.20.30.40", allowed_cidrs=[]
    ) == (False, "coa_allowlist_not_configured")
    assert validate_coa_target_ip(
        nas_ip_address="10.99.0.1", allowed_cidrs=["10.20.0.0/16"]
    ) == (False, "coa_target_outside_management_cidrs")
    assert validate_coa_target_ip(
        nas_ip_address="10.20.30.40", allowed_cidrs=["10.20.0.0/16"]
    ) == (True, None)
    assert validate_coa_target_ip(
        nas_ip_address="100.64.10.5", allowed_cidrs=["100.64.0.0/10"]
    ) == (True, None)


def test_radclient_disconnect_acked_naked_and_silent_timeout_classification() -> None:
    adapter = RadclientCoaAdapter()
    req = CoaDisconnectRequest(
        nas_ip_address="10.20.0.1",
        coa_port=3799,
        coa_secret="synthetic-coa-secret-never-in-argv",
        acct_session_id="sess-001",
        username="sub_alpha",
        framed_ip_address="10.77.0.10",
        timeout_seconds=2.0,
    )

    # 1. ACKED — verify -r 1 (single attempt, no blind retries) and secret never in argv
    ack_proc = MagicMock(
        returncode=0,
        stdout=b"Sent Disconnect-Request Id 1\nReceived Disconnect-ACK Id 1\n",
        stderr=b"",
    )
    with (
        patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
        patch("app.integrations.radius.coa.subprocess.run", return_value=ack_proc) as mock_run,
    ):
        res_ack = adapter.send_disconnect(req)
    assert res_ack.outcome == "ACKED"
    assert res_ack.error_code is None
    argv = mock_run.call_args.args[0]
    assert "-r" in argv and argv[argv.index("-r") + 1] == "1"
    assert "-S" in argv
    assert "synthetic-coa-secret-never-in-argv" not in " ".join(argv)

    # 2. NAKED
    nak_proc = MagicMock(
        returncode=1,
        stdout=b"Sent Disconnect-Request Id 2\nReceived Disconnect-NAK Id 2\n",
        stderr=b"(0) -: Expected Disconnect-ACK got Disconnect-NAK\n",
    )
    with (
        patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
        patch("app.integrations.radius.coa.subprocess.run", return_value=nak_proc),
    ):
        res_nak = adapter.send_disconnect(req)
    assert res_nak.outcome == "NAKED"
    assert res_nak.error_code == "disconnect_nak"

    # 3. FreeRADIUS 3.2.7 silent timeout: rc=1, Sent without Received, empty stderr
    silent_timeout_proc = MagicMock(
        returncode=1,
        stdout=b"Sent Disconnect-Request Id 3 from 0.0.0.0:12345 to 10.20.0.1:3799 length 30\n",
        stderr=b"",
    )
    with (
        patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
        patch("app.integrations.radius.coa.subprocess.run", return_value=silent_timeout_proc),
    ):
        res_to = adapter.send_disconnect(req)
    assert res_to.outcome == "TIMED_OUT"
    assert res_to.error_code == "coa_timeout"

    # 4. subprocess.TimeoutExpired
    with (
        patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
        patch(
            "app.integrations.radius.coa.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["radclient"], timeout=4.0),
        ),
    ):
        res_exp = adapter.send_disconnect(req)
    assert res_exp.outcome == "TIMED_OUT"
    assert res_exp.error_code == "coa_timeout"


def test_radclient_coa_supported_unsupported_and_invalid_requests() -> None:
    adapter = RadclientCoaAdapter()
    assert "Mikrotik-Rate-Limit" in ALLOWED_COA_ATTRIBUTES
    assert "Session-Timeout" in ALLOWED_COA_ATTRIBUTES

    # 1. Supported CoA ACKED
    ack_proc = MagicMock(
        returncode=0,
        stdout=b"Sent CoA-Request Id 10\nReceived CoA-ACK Id 10\n",
        stderr=b"",
    )
    with (
        patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
        patch("app.integrations.radius.coa.subprocess.run", return_value=ack_proc) as mock_run,
    ):
        res = adapter.send_coa(
            CoaChangeRequest(
                nas_ip_address="10.20.0.1",
                coa_port=3799,
                coa_secret="synthetic-secret",
                acct_session_id="sess-001",
                username="sub_alpha",
                attributes={"Mikrotik-Rate-Limit": "5000k/10000k", "Session-Timeout": "3600"},
            )
        )
    assert res.outcome == "ACKED"
    assert mock_run.call_args.args[0][-1] == "coa"

    # 2. Supported CoA NAKED
    nak_proc = MagicMock(
        returncode=1,
        stdout=b"Sent CoA-Request Id 11\nReceived CoA-NAK Id 11\n",
        stderr=b"(0) -: Expected CoA-ACK got CoA-NAK\n",
    )
    with (
        patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
        patch("app.integrations.radius.coa.subprocess.run", return_value=nak_proc),
    ):
        res_nak = adapter.send_coa(
            CoaChangeRequest(
                nas_ip_address="10.20.0.1",
                coa_port=3799,
                coa_secret="synthetic-secret",
                acct_session_id="sess-001",
                username="sub_alpha",
                attributes={"Session-Timeout": "3600"},
            )
        )
    assert res_nak.outcome == "NAKED"
    assert res_nak.error_code == "coa_nak"

    # 3. Unsupported attribute fails closed without spawning radclient
    with patch("app.integrations.radius.coa.subprocess.run") as mock_run:
        res_unsup = adapter.send_coa(
            CoaChangeRequest(
                nas_ip_address="10.20.0.1",
                coa_port=3799,
                coa_secret="synthetic-secret",
                acct_session_id="sess-001",
                username="sub_alpha",
                attributes={"Unsupported-Attr": "foo"},
            )
        )
    assert res_unsup.outcome == "ERROR"
    assert res_unsup.error_code == "unsupported_coa_attribute"
    mock_run.assert_not_called()

    # 4. Invalid/injection inputs fail closed without spawning radclient
    for bad_req in [
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            attributes={},
        ),
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            attributes={"Session-Timeout": "not-an-int"},
        ),
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess\nInjected=1",
            username="sub_alpha",
            attributes={"Session-Timeout": "300"},
        ),
        # Audit MATERIAL regression: comma-separated attribute injection in Framed-IP-Address
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            attributes={"Framed-IP-Address": "10.0.0.1, Arbitrary-Attr = 999"},
        ),
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            framed_ip_address="10.0.0.1, Session-Timeout = 999999",
            attributes={"Session-Timeout": "300"},
        ),
        # Audit MINOR regression: non-ASCII digits & uint32 overflow & bad NAS IP / timeout
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            attributes={"Session-Timeout": "4294967296"},
        ),
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            attributes={"Session-Timeout": "٣٦٠٠"},
        ),
        CoaChangeRequest(
            nas_ip_address="-x",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            attributes={"Session-Timeout": "300"},
        ),
        CoaChangeRequest(
            nas_ip_address="10.20.0.1",
            coa_port=3799,
            coa_secret="synthetic-secret",
            acct_session_id="sess-001",
            username="sub_alpha",
            attributes={"Session-Timeout": "300"},
            timeout_seconds=0.0,
        ),
    ]:
        with (
            patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
            patch("app.integrations.radius.coa.subprocess.run") as mock_run,
        ):
            bad_res = adapter.send_coa(bad_req)
        assert bad_res.outcome == "ERROR"
        assert bad_res.error_code == "invalid_coa_request"
        mock_run.assert_not_called()


@pytest.mark.parametrize("bad_port", [0, -1, 70000])
def test_radclient_rejects_invalid_port(bad_port: int) -> None:
    adapter = RadclientCoaAdapter()
    with (
        patch("app.integrations.radius.coa.shutil.which", return_value="/usr/bin/radclient"),
        patch("app.integrations.radius.coa.subprocess.run") as mock_run,
    ):
        res = adapter.send_disconnect(
            CoaDisconnectRequest(
                nas_ip_address="10.20.0.1",
                coa_port=bad_port,
                coa_secret="synthetic-secret",
                acct_session_id="sess-001",
                username="sub_alpha",
            )
        )
    assert res.outcome == "ERROR"
    assert res.error_code == "invalid_coa_request"
    mock_run.assert_not_called()
