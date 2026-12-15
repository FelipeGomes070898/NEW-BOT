"""Coloca todas as pastas numeradas com .py no sys.path (imports planos).
Uso: import bootstrap  (a raiz do projeto precisa estar no sys.path)."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))


def _setup():
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if not d.startswith((".", "__"))]
        if dp != ROOT and any(f.endswith(".py") for f in fn) and dp not in sys.path:
            sys.path.insert(0, dp)


_setup()
