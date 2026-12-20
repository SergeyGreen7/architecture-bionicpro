"""Republish affected dates on a change to the ClickHouse CDC stream."""

import logging
import time

import bionicpro_etl as etl


while True:
    try:
        changed = etl.reconcile()
        if changed:
            print(f"Republished {len(changed)} day(s) after CRM changes", flush=True)
    except Exception:
        # The checkpoint moves only after a successful publication.
        logging.exception("CDC publication failed, retrying")
    time.sleep(5)
