#!/usr/bin/env python3
"""Bola flutuante NurArm AI: posicao, toque e estado real."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "v9", "src"))

from nura_shell import NuraShell  # noqa: E402

MOCK = "/tmp/nura-test-orb.mock"


def main():
    with open(MOCK, "wb") as f:
        f.truncate(4352 * 1920)
    sh = NuraShell(mock=MOCK)
    sh.monitor = {"temperature": {"temp_c": 47.0, "type": "cpu",
                                  "zone": "z"},
                  "ram_txt": "1.2 / 5.5 GB"}
    sh.render()
    x, y, w, h = sh.agent_orb_rect()
    assert x > 1500 and y < 60, (x, y)
    opened = []
    sh.activate_app = lambda key: opened.append(key)
    assert sh._agent_orb_tap(x + w // 2, y + 100)
    assert opened == ["assistant"], opened
    assert not sh._agent_orb_tap(900, 500)
    estado = sh.agent_state()
    assert "online" in estado and estado["name"]
    assert estado["label"] in ("Modo local - sem chave",
                               "Muse conectado",
                               "Pronto para ajudar"), estado
    # avatar real do Muse decodifica do asset .b64 do repo
    surf = sh._muse_avatar_surface()
    assert surf is not None and surf.get_width() >= 128, surf
    # estado honesto: Muse conectado so anthropic + chave
    import nura_assistant
    orig = nura_assistant.load_config
    try:
        for cfg, esperado in (
                ({"provider": "anthropic", "api_key": "x"},
                 "Muse conectado"),
                ({"provider": "anthropic", "api_key": ""},
                 "Modo local - sem chave"),
                ({"provider": "openai", "api_key": "x"},
                 "Pronto para ajudar")):
            nura_assistant.load_config = lambda c=cfg: dict(c)
            sh._agent_state_cache = None
            assert sh.agent_state()["label"] == esperado, cfg
    finally:
        nura_assistant.load_config = orig
        sh._agent_state_cache = None
    print("agent orb OK", estado)


if __name__ == "__main__":
    main()
