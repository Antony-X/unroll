"""python -m unroll: the same as the `unroll` command (see unroll/cli.py)."""
import sys

from .cli import main

sys.exit(main())
