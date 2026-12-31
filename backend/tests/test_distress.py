import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
from fastapi.testclient import TestClient

DB = os.path.join(tempfile.mkdtemp(prefix="agartha-tests-"), "test.sqlite3")  # Its own folder: models are saved next to it.
os.environ["AGARTHA_DB"] = DB
os.environ["AGARTHA_AUDIT_DB"] = DB + ".audit"
os.environ["AGARTHA_MLFLOW"] = "0"

from agartha import actions, cases, demo, edgar, news, peers, projects, rag, ratios, registry, risk, store, text  # noqa: E402
from agartha.main import app  # noqa: E402


def setUpModule():
    demo.generate()


class RatioTests(unittest.TestCase):
    def test_altman_z_double_prime(self):
        row = dict(assets=100, cur_assets=40, cur_liab=30, liab=60, retained=20, op_income=10, equity=40)
        self.assertAlmostEqual(ratios.altman(row), 6.56 * 0.1 + 3.26 * 0.2 + 6.72 * 0.1 + 1.05 * 40 / 60)
        self.assertEqual(ratios.zone(2.7), "safe")
        self.assertEqual(ratios.zone(0.5), "distress")

    def test_missing_input_gives_nan_not_a_guess(self):
        f = ratios.features_from({"assets": 100, "cur_assets": None, "cur_liab": 30, "liab": 60, "equity": 40}, None)
        self.assertNotEqual(f["current_ratio"], f["current_ratio"])
        self.assertNotEqual(f["altman_z"], f["altman_z"])


class ModelTests(unittest.TestCase):
    def test_labels_never_look_past_the_filing_date(self):
        df = risk.get_model().df
        failed = df[df["bankrupt_date"].notna()]
        self.assertTrue((failed["filed"] < failed["bankrupt_date"]).all())
        self.assertTrue((failed[failed["months_to_failure"] > risk.HORIZON]["y"] == 0).all())
        self.assertTrue((failed[failed["months_to_failure"] <= risk.HORIZON]["y"] == 1).all())

    def test_training_rows_have_a_resolved_outcome(self):
        m = risk.get_model()
        cutoff = m.df["filed"].max() - pd.Timedelta(days=int(risk.HORIZON * 30.44))
        self.assertTrue((m.resolved["filed"] <= cutoff).all())

    def test_validation_is_walk_forward_and_beats_chance(self):
        v = risk.get_model().metrics
        self.assertTrue(v["available"])
        self.assertGreater(v["auc"], 0.7)
        self.assertGreater(len(v["per_year"]), 3)

    def test_probabilities_are_calibrated_to_the_base_rate(self):
        m = risk.get_model()
        self.assertAlmostEqual(float(m.probability(m.resolved).mean()), m.base, delta=0.03)

    def test_stress_makes_things_worse_and_actions_make_them_better(self):
        m = risk.get_model()
        cik = next(iter(actions.pairs(m)))
        s = actions.stress(m, cik, revenue_pct=-0.2, cost_pct=0.1, rate_bp=200, supply_days=30)
        self.assertGreater(s["after"]["probability"], s["before"]["probability"])
        none = actions.stress(m, cik)
        self.assertAlmostEqual(none["after"]["probability"], none["before"]["probability"], places=12)
        board = actions.score(m, list(actions.pairs(m).values()))
        riskiest = list(actions.pairs(m))[int(board["probability"].idxmax())]
        plan = actions.plan(m, riskiest)
        self.assertTrue(plan)
        for a in plan:
            self.assertLess(a["probability_after"], a["probability_before"])


class NewsTests(unittest.TestCase):
    RSS = (b"<rss><channel><item><title>Port strike disrupts shipping - Wire</title><link>http://a</link>"
           b"<description>&lt;b&gt;Freight delays&lt;/b&gt; at the port</description><pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate></item>"
           b"</channel></rss>")

    def test_parse_classify_and_dedupe(self):
        item = news.parse(self.RSS)[0]
        self.assertEqual(item["summary"], "Freight delays at the port")
        self.assertEqual(news.classify(item["title"], item["summary"])[0], "supply_chain")
        self.assertEqual(news.item_id("Port strike disrupts shipping - Wire"), news.item_id("PORT STRIKE disrupts shipping - Other Source"))

    def test_sec_8k_distress_item_is_tagged(self):
        item = {"title": "8-K - ACME CORP (0000123456) (Filer)", "summary": "Item 8.01 Other. Item 1.03 Bankruptcy or Receivership"}
        self.assertEqual(news.sec_tags(item), ("0000123456", "1.03"))

    def test_sec_feeds_are_skipped_without_a_contact(self):
        os.environ.pop("AGARTHA_EDGAR_CONTACT", None)
        report = news.refresh([("SEC test", "http://127.0.0.1:9/none", True)])
        self.assertTrue(report[0]["status"].startswith("skipped"))

    def test_future_dates_are_clamped(self):
        self.assertLessEqual(news.iso("Tue, 15 Dec 2099 10:00:00 GMT"), datetime.now(timezone.utc).isoformat(timespec="seconds"))


class EdgarTests(unittest.TestCase):
    @staticmethod
    def fact(end, val, filed, start=None, form="10-K"):
        e = {"end": end, "val": val, "filed": filed, "form": form}
        if start:
            e["start"] = start
        return e

    def test_annual_rows_keep_first_reported_10k_values_only(self):
        f = self.fact
        facts = {"facts": {"us-gaap": {
            "Assets": {"units": {"USD": [f("2020-12-31", 100, "2021-02-20"), f("2020-12-31", 999, "2022-02-20"),
                                         f("2020-09-30", 5, "2020-11-01", form="10-Q")]}},
            "Liabilities": {"units": {"USD": [f("2020-12-31", 60, "2021-02-20")]}},
            "Revenues": {"units": {"USD": [f("2020-12-31", 50, "2021-02-20", "2020-01-01"),
                                           f("2020-12-31", 12, "2021-02-20", "2020-10-01")]}}}}}
        rows = edgar.annual_rows(facts)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["assets"], rows[0]["revenue"], rows[0]["filed"]), (100, 50, "2021-02-20"))

    def test_sector_mapping_excludes_financials(self):
        self.assertIsNone(edgar.sector_for(6021))
        self.assertEqual(edgar.sector_for(5311), "Retail")

    def test_ingest_refuses_to_run_without_a_contact(self):
        os.environ.pop("AGARTHA_EDGAR_CONTACT", None)
        with self.assertRaises(edgar.ContactMissing):
            edgar.ingest()


class TextTests(unittest.TestCase):
    def test_going_concern_language_is_found(self):
        s = text.signals("Our auditors have expressed substantial doubt about our ability to continue as a going concern.")
        self.assertEqual(s["signals"][0]["signal"], "Going-concern doubt")


class MetricsTests(unittest.TestCase):
    def test_scrape_exposes_model_and_data_gauges(self):
        client = TestClient(app)
        client.get("/api/v1/companies?limit=1")
        body = client.get("/metrics").text
        for name in ("agartha_http_requests_total", "agartha_model_loaded 1.0", "agartha_firms{status=\"active\"}", "agartha_news_items", "agartha_library_docs"):
            self.assertIn(name, body)

SAMPLE_10K = """<html><body><p>TABLE OF CONTENTS</p><p>Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations 24</p>
<p>Item 7A. Quantitative and Qualitative Disclosures About Market Risk 31</p><p>Item 1. Business</p><p>We operate 400 stores across the United States.</p>
<p>Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations</p>
<p>Net sales decreased 12% to $2.1 billion in fiscal 2019 due to lower store traffic and fewer promotional events. Our headquarters is in Dallas, Texas.
Gross margin declined 180 basis points because of higher freight costs and an unfavorable product mix. Selling, general and administrative expenses decreased
$41 million primarily as a result of the closure of 40 underperforming stores. Interest expense increased $18 million as a result of higher borrowings under our
term loan. We recorded a goodwill impairment charge of $95 million because projected cash flows from the segment declined. Cash flows from operations decreased
because working capital increased as inventory levels rose. The Company was incorporated in Delaware in 1987. Our fiscal year ends on the Saturday closest to January 31.
Revenue from the e-commerce channel increased 9% driven by strong demand for home goods. Liquidity needs are met through our credit facility and cash on hand.
We believe that our existing cash will be sufficient for the next twelve months. This report should be read together with the notes to the financial statements.
The following discussion covers the results of operations for each of the last three fiscal years and should be read with the consolidated financial statements.
Operating income fell to $12 million from $140 million because lower sales did not cover our fixed occupancy costs. Our largest vendors are located in Asia.
Restructuring charges of $30 million were recorded because we exited three distribution centers. Cash used in investing activities declined as capital expenditures
were reduced to conserve liquidity. We do not have any off-balance sheet arrangements that are material to our financial condition at this time.</p>
<p>Item 7A. Quantitative and Qualitative Disclosures About Market Risk</p><p>Our exposure to interest rate risk relates to borrowings under the term loan.</p></body></html>"""


class ReasonsTests(unittest.TestCase):
    def test_item7_skips_the_table_of_contents_and_stops_at_7a(self):
        from agartha import reasons
        body = rag._html_text(SAMPLE_10K)
        section = reasons.item7(body)
        self.assertIn("Net sales decreased 12%", section)
        self.assertNotIn("exposure to interest rate risk", section)
        self.assertNotIn("We operate 400 stores", section)

    def test_pipeline_keeps_reasons_and_indexes_and_searches_them(self):
        import time
        import joblib
        from agartha import causal, reasons, store
        model = store.ROOT / ".agartha" / "copec" / "causal.joblib"
        if not model.exists():
            self.skipTest("train the causal model first: python -m agartha.jobs causal")
        os.environ["AGARTHA_SENTIMENT"] = "0"
        causal._cache["m"] = joblib.load(model)
        fid = reasons.submit("Sample Retail Co", 2019, "10-K", rag._html_text(SAMPLE_10K), "SMPL")
        for _ in range(60):
            row = next(f for f in reasons.filings() if f["id"] == fid)
            if row["status"] != "processing":
                break
            time.sleep(0.5)
        self.assertEqual(row["status"], "done", row)
        self.assertGreaterEqual(row["causal"], 1)  # The baseline is strict; it finds the plain "decreased due to" sentence.
        hits = reasons.search("why did sales decrease", "Sample Retail Co")
        self.assertTrue(hits and "decreased" in hits[0]["text"].lower())
        self.assertFalse(any("Dallas" in h["text"] for h in reasons.search("headquarters Dallas", "Sample Retail Co")))
        series = reasons.indexes("Sample Retail Co")["questions"]
        self.assertEqual(len(series), len(reasons.PRESETS))
        self.assertTrue(any(q["series"][0]["matches"] for q in series))
        reasons.remove(fid)
        self.assertEqual(reasons.indexes("Sample Retail Co")["years"], [])


class ReportDateTests(unittest.TestCase):
    def test_a_later_restatement_does_not_move_or_change_a_report(self):
        def fact(val, end, filed, start=None):
            return {"val": val, "end": end, "filed": filed, "form": "10-K"} | ({"start": start} if start else {})
        usd = lambda *facts: {"units": {"USD": list(facts)}}
        rows = edgar.annual_rows({"facts": {"us-gaap": {
            "Assets": usd(fact(90, "2017-12-31", "2019-02-25"), fact(100, "2018-12-31", "2019-02-25"), fact(105, "2018-12-31", "2020-02-25")),
            "Liabilities": usd(fact(60, "2018-12-31", "2019-02-25")),
            "Revenues": usd(fact(50, "2018-12-31", "2019-02-25", "2018-01-01")),
            "InterestExpense": usd(fact(7, "2018-12-31", "2020-02-25", "2018-01-01"))}}})
        self.assertEqual([(r["period"], r["filed"], r["assets"]) for r in rows], [("2018-12-31", "2019-02-25", 100)])
        self.assertNotIn("interest_exp", rows[0])


class StoryTests(unittest.TestCase):
    """Failures, Cases and Ask: the parts that turn figures or a document into an explanation."""

    STATEMENTS = """Annual report. (in millions) Consolidated balance sheet. Cash and cash equivalents $ 18 $ 60 Total current assets 210 330
        Total assets 640 810 Total current liabilities 380 300 Total liabilities 610 640 Total stockholders' equity 30 170
        Statement of operations. Net sales $ 820 $ 990 Operating income (loss) (35) 22 Interest expense 44 38 Net loss (92) (14) """

    def test_figures_are_read_from_statements(self):
        prev, cur = projects.from_document(self.STATEMENTS)
        self.assertEqual((cur["assets"], cur["revenue"], cur["net_income"], cur["op_income"]), (640e6, 820e6, -92e6, -35e6))
        self.assertEqual((prev["cash"], prev["equity"]), (60e6, 170e6))

    def test_prose_without_statements_gives_no_figures(self):
        self.assertEqual(projects.from_document("Total assets were $ 640 $ 810 but nothing else was reported by the company."), [])

    def test_a_document_gets_a_chance_scenarios_and_a_plan(self):
        client = TestClient(app)
        made = client.post("/api/v1/cases/file", json={"title": "Statement Co", "sector": "Retail", "text": self.STATEMENTS + " The company sells home goods." * 20}).json()
        got = client.get("/api/v1/cases/files/" + made["id"]).json()
        client.post(f"/api/v1/cases/files/{made['id']}/remove", json={})
        self.assertEqual(got["story"]["basis"], "document")
        self.assertEqual(len(got["story"]["timeline"]), 2)
        kinds = {s["kind"]: s["probability"] for s in got["story"]["scenarios"]}
        self.assertLess(kinds["fix"], kinds["now"])
        self.assertTrue(got["story"]["plan"])

    def test_post_mortem_uses_only_what_was_known_at_the_time(self):
        model = risk.get_model()
        cik = model.df.loc[model.df["bankrupt_date"].notna(), "cik"].iloc[-1]
        got = peers.post_mortem(model, cik)
        self.assertTrue(got["failed"] and got["timeline"])
        first = model.df["filed"].dt.year.min()
        self.assertEqual(model.asof(model.df[model.df["filed"].dt.year == first].head(1)), [None])

    def test_ask_answers_from_a_pasted_document_and_does_not_keep_it(self):
        client = TestClient(app)
        docs = len(client.get("/api/v1/library").json()["docs"])
        body = "Sales fell because shoppers moved online. The company owed five billion dollars to its lenders. It filed for bankruptcy in September 2017."
        got = client.post("/api/v1/ask", json={"question": "How much did it owe its lenders?", "text": body}).json()
        self.assertIn("five billion", got["answer"])
        self.assertEqual(got["sources"][0]["publisher"], "Your document")
        self.assertTrue(client.post("/api/v1/ask", json={"question": "What happened?", "text": body}).json()["answer"])
        self.assertEqual(len(client.get("/api/v1/library").json()["docs"]), docs)

    def test_company_names_match_on_whole_words(self):
        self.assertEqual(projects._name("Toys-R-Us"), projects._name("TOYS R US INC"))
        self.assertEqual(projects._name("HERTZ GLOBAL HOLDINGS, INC")[:1], projects._name("Hertz"))


class CaseTests(unittest.TestCase):
    def test_network_ranks_failures_and_what_if_lowers_risk(self):
        import numpy as np
        rng = np.random.default_rng(0)
        x = pd.DataFrame(rng.normal(size=(600, 6)), columns=[f"Cash ratio {i}" for i in range(6)])
        y = (x.iloc[:, 0] + 0.5 * rng.normal(size=600) < -1.4).astype(int).to_numpy()
        net, shift = cases._fit(x, y)
        p = cases._prob(net, shift, x)
        self.assertGreater(p[y == 1].mean(), p[y == 0].mean())
        cases._state = {"x": x, "y": y, "oof": p, "net": net, "shift": shift, "median": x[y == 0].median(),
                        "corr": np.eye(6), "levers": np.ones(6, bool), "metrics": {"base_rate": float(y.mean())}}
        try:
            row = int(np.flatnonzero(y == 1)[0])
            plan = cases.what_if(row)
            self.assertLessEqual(plan["end"], plan["start"])
            self.assertTrue(all(s["effect"] > 0 for s in plan["steps"]))
        finally:
            cases._state = {}


class LogTests(unittest.TestCase):
    def test_access_log_keeps_its_values_and_hides_keys(self):
        import logging
        from uvicorn.logging import AccessFormatter
        from agartha.security import Redactor
        key = "agk_" + "a1B2" * 5
        record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', ("127.0.0.1", "GET", "/x?k=" + key, "1.1", 200), None)
        Redactor().filter(record)
        line = AccessFormatter('%(client_addr)s "%(request_line)s" %(status_code)s', use_colors=False).format(record)
        self.assertIn("127.0.0.1", line)
        self.assertNotIn(key, line)


class ApiTests(unittest.TestCase):
    client = TestClient(app)

    def test_meta_states_the_data_source(self):
        m = self.client.get("/api/v1/meta").json()
        self.assertTrue(m["synthetic"])
        self.assertIn("not investment advice", m["disclaimer"])

    def test_company_profile_has_every_section(self):
        first = self.client.get("/api/v1/companies?limit=1").json()["companies"][0]
        d = self.client.get(f"/api/v1/companies/{first['cik']}").json()
        for key in ("probability", "band", "altman", "beneish", "drivers", "history", "peers", "similar_failures", "actions", "news"):
            self.assertIn(key, d)
        self.assertEqual(self.client.post("/api/v1/stress", json={"cik": first["cik"], "revenue_pct": -0.1}).status_code, 200)

    def test_inputs_are_validated(self):
        self.assertEqual(self.client.get("/api/v1/companies/abc").status_code, 422)
        self.assertEqual(self.client.post("/api/v1/stress", json={"cik": "9000000001", "revenue_pct": -5}).status_code, 422)
        self.assertEqual(self.client.get("/api/v1/impact?event=nonsense").status_code, 422)

    def test_failures_report_lists_patterns(self):
        f = self.client.get("/api/v1/failures").json()
        self.assertGreater(f["count"], 10)
        self.assertTrue(f["patterns"])
        self.assertTrue(self.client.get(f"/api/v1/failures/{f['firms'][0]['cik']}").json()["timeline"])

    def test_news_impact_ranks_exposed_firms(self):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        store.write("INSERT OR IGNORE INTO news VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [("t1", now, now, "test", "Port strike disrupts shipping", "http://x", "", "supply_chain", json.dumps(["Retail"]), "[]")])
        self.assertEqual(self.client.get("/api/v1/news?event=supply_chain").json()["items"][0]["title"], "Port strike disrupts shipping")
        firms = self.client.get("/api/v1/impact?event=supply_chain&sectors=Retail").json()["firms"]
        self.assertTrue(firms)
        self.assertGreaterEqual(firms[0]["delta"], firms[-1]["delta"])

    def test_library_answers_with_citations_and_blocks_private_links(self):
        old = rag.add("Old paper", "Hotels sell rooms to travellers in summer and winter. " * 10)
        rag.ask("hotels rooms")
        rag.remove(old["id"])  # The next paper arrives in the same second, and the answer must still find it.
        body = ("Boards should watch liquidity closely because covenant breaches and falling interest cover come first. " * 8
                + "Private credit lenders now fund mid-sized companies that banks left behind. " * 8)
        self.client.post("/api/v1/library/add", json={"title": "Test paper", "text": body, "publisher": "TestFirm"})
        answer = self.client.post("/api/v1/ask", json={"question": "what do boards watch about covenant breaches"}).json()
        self.assertEqual(answer["sources"][0]["publisher"], "TestFirm")
        self.assertIn("covenant", answer["sources"][0]["text"])
        self.assertEqual(self.client.post("/api/v1/library/add", json={"url": "http://127.0.0.1:8000/"}).status_code, 422)
        self.assertEqual(self.client.post("/api/v1/library/add", json={"title": "Tiny", "text": "too short"}).status_code, 422)


class GovernanceTests(unittest.TestCase):
    """Versions, the test set, the prediction log, promotion and rollback, drift and outcomes."""

    def setUp(self):
        self.model = risk.get_model()
        self.original = registry.champion_id()

    def tearDown(self):
        registry.promote(self.original)
        risk.reload_served()

    def test_test_set_is_reported_apart_from_validation(self):
        t = self.model.metrics["test"]
        self.assertTrue(t["available"])
        self.assertLess(t["train_rows"], len(self.model.resolved))
        self.assertGreater(t["auc"], 0.5)
        self.assertIn("auc_altman_only", t)

    def test_predictions_are_logged_with_the_version_that_scored_them(self):
        cik = self.model.df["cik"].iloc[0]
        TestClient(app).get(f"/api/v1/companies/{cik}")
        logged = store.read("SELECT model FROM predictions WHERE cik = ?", (cik,))
        self.assertIn(self.model.version, set(logged["model"]))

    def test_promotion_and_rollback_switch_the_served_version(self):
        other = "0" * 12
        registry.save(other, SimpleNamespace(pipe=self.model.pipe, base=self.model.base, metrics={"auc": 0.5}))
        registry.promote(other)
        risk.reload_served()
        self.assertEqual(risk.get_model().version, other)
        self.assertEqual(registry.rollback(), self.original)
        risk.reload_served()
        self.assertEqual(risk.get_model().version, self.original)

    def test_a_version_without_its_file_cannot_be_promoted(self):
        with self.assertRaises(KeyError):
            registry.promote("f" * 12)

    def test_drift_and_simulation_cover_every_ratio(self):
        report = registry.drift(self.model)
        self.assertEqual(len(report["features"]), len(ratios.MODEL_FEATURES))
        self.assertIn("mean_after", registry.simulate(self.model, "current_ratio", 1.0))

    def test_psi_is_zero_for_the_same_sample_and_large_for_a_shift(self):
        import numpy as np
        x = np.random.default_rng(1).normal(size=500)
        self.assertLess(registry.psi(x, x), 1e-6)
        self.assertGreater(registry.psi(x, x + 2), 0.25)

    def test_monitoring_and_version_routes_answer(self):
        client = TestClient(app)
        self.assertEqual(client.get("/api/v1/model/versions").status_code, 200)
        body = client.get("/api/v1/monitoring?feature=current_ratio&shift=0.5").json()
        self.assertIn("outcomes", body)
        self.assertIn("simulation", body)
        self.assertEqual(client.get("/api/v1/monitoring?feature=nope").status_code, 422)
        self.assertEqual(client.post("/api/v1/model/promote", json={"version": "f" * 12}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
