"""Lets `python -m datapipeline` run the same command as `datapipeline`."""

from datapipeline.cli import main

raise SystemExit(main())
