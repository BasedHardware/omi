"""Worker-image entry point for the one-shot staging privacy qualification."""

import argparse
import json
import logging
from pathlib import Path

from omi_logging import configure_logging
from utils.batch_pipeline.staging_privacy_probe import Manifest, qualify
from utils.staging_fence import STAGING_DEPLOYMENT, STAGING_PROJECT

configure_logging('staging-privacy-probe', environment=STAGING_DEPLOYMENT, project=STAGING_PROJECT)
logger = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    args = parser.parse_args()
    receipt = qualify(Manifest.load(args.manifest))
    logger.info('staging privacy qualification receipt %s', json.dumps(receipt, sort_keys=True))
    return 0 if all(receipt['shadow_matches'].values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
