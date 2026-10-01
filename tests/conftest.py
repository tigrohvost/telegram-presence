"""Test fixtures: configure the hooks layer with the source agent's persona.

The suite was adapted from the live agent (Rain), whose name appears in
prompt/scene assertions; configuring it here keeps those assertions exact
while the package itself stays agent-neutral.
"""
import pytest

from telegram_presence import hooks


@pytest.fixture(autouse=True)
def _rain_persona():
    # Hooks are process-global: reset the injectable self-reference rule too,
    # so a test that installs one cannot leak it into the rest of the suite.
    hooks.configure(
        agent_name="Rain",
        name_terms=hooks.DEFAULT_NAME_TERMS,
        state_loader=lambda: {},
        interlocutor_context_loader=lambda root, candidates: {},
        self_context_loader=lambda *args, **kwargs: "",
        self_reference_invariant="",
        self_reference_violation=lambda text: False,
    )
    yield
