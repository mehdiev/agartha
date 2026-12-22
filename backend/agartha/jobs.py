"""Command line for the scheduled jobs.

  python -m agartha.jobs demo                  load the synthetic demo cohort (no network)
  python -m agartha.jobs ingest --active 400   pull SEC filings (needs AGARTHA_EDGAR_CONTACT)
  python -m agartha.jobs docs [url ...]        add papers to the research library (PwC and peers by default)
  python -m agartha.jobs causal                train the baseline causal-sentence model on CR-COPEC
  python -m agartha.jobs finbert               fine-tune FinBERT on CR-COPEC (slow on a CPU; needs transformers)
  python -m agartha.jobs reasons TICKER        read the latest 10-Ks of a company (needs AGARTHA_EDGAR_CONTACT)
  python -m agartha.jobs news                  fetch the news feeds once
  python -m agartha.jobs news --every 30       keep fetching every 30 minutes
"""
import argparse
import time

from dotenv import load_dotenv

load_dotenv()

from . import cases, causal, demo, edgar, finbert, news, rag, reasons


def main():
    parser = argparse.ArgumentParser(prog="agartha.jobs")
    sub = parser.add_subparsers(dest="job", required=True)
    sub.add_parser("demo")
    ingest = sub.add_parser("ingest")
    ingest.add_argument("--active", type=int, default=400)
    ingest.add_argument("--from-year", type=int, default=2011)
    feed = sub.add_parser("news")
    feed.add_argument("--every", type=int, default=0, help="minutes between runs; 0 runs once")
    sub.add_parser("cases")
    sub.add_parser("causal")
    sub.add_parser("finbert")
    reason = sub.add_parser("reasons")
    reason.add_argument("ticker")
    reason.add_argument("--years", type=int, default=3)
    docs = sub.add_parser("docs")
    docs.add_argument("urls", nargs="*", help="papers to add; none adds the built-in PwC and peer list")
    args = parser.parse_args()
    if args.job == "docs":
        for link in args.urls or rag.SEED:
            try:
                print("added", rag.add_url(link))
            except Exception as error:  # One bad link must not stop the rest.
                print("skipped", link, "-", error)
    elif args.job == "causal":
        print(causal.train())
    elif args.job == "finbert":
        print(finbert.train())
    elif args.job == "reasons":
        try:
            print(reasons.from_edgar(args.ticker, args.years))
            while any(f["status"] == "processing" for f in reasons.filings()):
                time.sleep(2)
        except edgar.ContactMissing as error:
            raise SystemExit(str(error))
    elif args.job == "cases":
        print(cases.train()["metrics"])
    elif args.job == "demo":
        print(f"loaded {demo.generate()} synthetic firms")
    elif args.job == "ingest":
        try:
            print(edgar.ingest(args.active, args.from_year))
        except edgar.ContactMissing as error:
            raise SystemExit(str(error))
    else:
        while True:
            for row in news.refresh():
                print(f"{row['feed']}: {row['status']} ({row['new']} new)")
            if not args.every:
                break
            time.sleep(args.every * 60)


if __name__ == "__main__":
    main()
