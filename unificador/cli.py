from __future__ import annotations

import argparse
import logging
import shutil
import sys
from pathlib import Path

from .config import Config
from .logging_config import configure_logging
from .pipeline import run_batch

log = logging.getLogger(__name__)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="unificador",
        description="Batch pipeline: clean URL lists, download, normalize, merge as A4 PDFs.",
    )
    parser.add_argument(
        "-p", "--proposta", action="append", default=None,
        help="process only this proposta (stem of the .txt). Repeat for multiple.",
    )
    parser.add_argument("--propostas-dir", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--tmp-dir", type=Path, default=None)
    parser.add_argument("--workers", type=int, default=None, help="parallel downloads per proposta")
    parser.add_argument("--retries", type=int, default=None, help="max retries per download")
    parser.add_argument(
        "--max-size-mb", type=int, default=None,
        help="reject downloads larger than this (default 200MB)",
    )
    parser.add_argument(
        "-f", "--force", action="store_true",
        help="rebuild even if the output PDF already exists",
    )
    parser.add_argument(
        "--keep-tmp", action="store_true",
        help="keep tmp/ contents after a successful run",
    )
    parser.add_argument(
        "--clean-tmp", action="store_true",
        help="wipe tmp/ before running",
    )
    parser.add_argument("-v", "--verbose", action="count", default=1, help="-v info, -vv debug")
    parser.add_argument("-q", "--quiet", action="store_true", help="suppress info logs")
    return parser.parse_args(argv)


def _build_config(args: argparse.Namespace) -> Config:
    base = Config()
    overrides: dict[str, object] = {}
    if args.propostas_dir is not None:
        overrides["propostas_dir"] = args.propostas_dir
    if args.output_dir is not None:
        overrides["output_dir"] = args.output_dir
    if args.tmp_dir is not None:
        overrides["tmp_dir"] = args.tmp_dir
    if args.workers is not None:
        overrides["max_workers"] = max(1, args.workers)
    if args.retries is not None:
        overrides["max_retries"] = max(0, args.retries)
    if args.max_size_mb is not None:
        overrides["max_download_bytes"] = max(1, args.max_size_mb) * 1024 * 1024
    overrides["force"] = args.force
    overrides["keep_tmp"] = args.keep_tmp
    return base.with_overrides(**overrides)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    verbosity = 0 if args.quiet else args.verbose
    config = _build_config(args)
    configure_logging(verbosity=verbosity, errors_log=config.errors_log)

    if args.clean_tmp and config.tmp_dir.exists():
        log.info("wiping %s", config.tmp_dir)
        shutil.rmtree(config.tmp_dir, ignore_errors=True)

    results = run_batch(config, only=args.proposta)
    if not results:
        log.error("no propostas processed; place .txt files in %s", config.propostas_dir)
        return 2

    successes = [r for r in results if r.ok and not r.skipped]
    failures = [r for r in results if not r.ok]
    skipped = [r for r in results if r.skipped]

    for r in failures:
        log.error("FAILED %s: %s", r.name, r.error)

    log.info(
        "summary: %d ok, %d skipped, %d failed (of %d)",
        len(successes), len(skipped), len(failures), len(results),
    )

    if not config.keep_tmp and not failures:
        log.debug("cleaning tmp/")
        shutil.rmtree(config.tmp_dir, ignore_errors=True)

    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
