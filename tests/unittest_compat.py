"""Assertions de style unittest pour les classes de test exécutées par pytest.

Les anciens tests, écrits avec ``unittest``, utilisent ``self.assertEqual`` et consorts. Une fois
convertis en classes pytest (pour accéder à la fixture ``hass`` du vrai Home Assistant), ils gardent
ces assertions grâce à ce mixin, sans réécrire le corps de chaque test.
"""

from __future__ import annotations

from typing import Any
import unittest

_ASSERTIONS = unittest.TestCase()
_ASSERTIONS.maxDiff = None


class UnittestAssertions:
    """Délègue ``assert*``, ``fail``, ``skipTest`` et ``subTest`` à un ``unittest.TestCase``."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("assert") or name in ("fail", "skipTest", "subTest", "failureException"):
            return getattr(_ASSERTIONS, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")
