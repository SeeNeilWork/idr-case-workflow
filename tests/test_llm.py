"""The optional --llm path, fully mocked. No network, no API key."""

import json

import pytest

from idr_case_workflow import cli, llm

ENV = {
    llm.ENV_BASE_URL: "https://llm.invalid/v1/",
    llm.ENV_API_KEY: "test-key-not-real",
    llm.ENV_MODEL: "test-model",
}
ORIGINAL = "Offer: $600.00, which is 150.0% of the QPA. Patient acuity was high."


def fake(content):
    calls = []

    def transport(url, headers, body):
        calls.append((url, headers, json.loads(body)))
        return {"choices": [{"message": {"content": content}}]}

    return transport, calls


def test_clean_redraft_is_accepted():
    transport, calls = fake("The offer is $600.00 (150.0% of the QPA); acuity was high.")
    out = llm.redraft(ORIGINAL, ENV, transport)
    assert out.startswith("The offer is $600.00")
    url, headers, body = calls[0]
    assert url == "https://llm.invalid/v1/chat/completions"
    assert headers["Authorization"] == "Bearer test-key-not-real"
    assert body["model"] == "test-model"


@pytest.mark.parametrize(
    "bad",
    [
        "The offer is far below billed charges.",
        "The offer is 250% of the Medicare rate.",
        "Usual and customary charges support $600.00.",
    ],
)
def test_prohibited_factor_text_is_refused(bad):
    transport, _ = fake(bad)
    with pytest.raises(llm.LLMRejected, match="prohibited factor"):
        llm.redraft(ORIGINAL, ENV, transport)


def test_new_dollar_amounts_are_refused():
    transport, _ = fake("The offer is $900.00.")
    with pytest.raises(llm.LLMRejected, match="new dollar amounts"):
        llm.redraft(ORIGINAL, ENV, transport)


def test_malformed_response_is_refused():
    with pytest.raises(llm.LLMRejected):
        llm.redraft(ORIGINAL, ENV, lambda *_: {"choices": []})


def test_missing_configuration():
    with pytest.raises(llm.LLMUnavailable):
        llm.redraft(ORIGINAL, {})


def _run_cli(monkeypatch, capsys, content):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    transport, _ = fake(content)
    monkeypatch.setattr(llm, "_urllib_transport", transport)
    code = cli.main(["offer", "IDR-0005", "--as-of", "2026-12-04", "--llm"])
    out = capsys.readouterr()
    assert "test-key-not-real" not in out.out + out.err
    return code, out.out


def test_cli_llm_rejection_falls_back_to_template(monkeypatch, capsys):
    code, out = _run_cli(monkeypatch, capsys, "Compared with Medicare this is fair.")
    assert code == 0
    assert "LLM redraft rejected" in out
    assert "RATIONALE DRAFT (template" in out


def test_cli_llm_accepted_redraft(monkeypatch, capsys):
    code, out = _run_cli(monkeypatch, capsys, "Plain redraft that keeps the QPA in view.")
    assert code == 0
    assert "llm redraft, checked" in out
    assert "Plain redraft that keeps the QPA in view." in out


def test_cli_llm_network_error_falls_back(monkeypatch, capsys):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)

    def boom(*_):
        raise OSError("no network in tests")

    monkeypatch.setattr(llm, "_urllib_transport", boom)
    assert cli.main(["offer", "IDR-0005", "--as-of", "2026-12-04", "--llm"]) == 0
    assert "LLM endpoint error" in capsys.readouterr().out


def test_cli_llm_unconfigured_is_a_clear_error(monkeypatch, capsys):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)
    assert cli.main(["offer", "IDR-0005", "--as-of", "2026-12-04", "--llm"]) == 2
    assert "--llm needs" in capsys.readouterr().err
