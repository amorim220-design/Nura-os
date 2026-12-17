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
    print("agent orb OK", estado)


if __name__ == "__main__":
    main()
