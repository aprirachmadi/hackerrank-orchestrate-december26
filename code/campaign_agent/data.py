"""Read-only retrieval tools over the dataset's SQLite files."""
import csv, os, sqlite3

DATA = os.environ.get("DATASET_DIR") or os.path.join(os.path.dirname(__file__), "..", "..", "dataset")


class Store:
    def __init__(self, root=DATA):
        self.root = root
        self.calls = []  # evidence-retrieval trace

    def _q(self, db, sql, *args):
        c = sqlite3.connect(os.path.join(self.root, db + ".sqlite"))
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(sql, args)]
        finally:
            c.close()

    def _log(self, tool, **kw):
        self.calls.append({"tool": tool, **kw})

    # ---- tools -------------------------------------------------------
    def get_brief(self, campaign_id):
        self._log("get_brief", campaign_id=campaign_id)
        for fn in os.listdir(os.path.join(self.root, "campaign_briefs")):
            t = open(os.path.join(self.root, "campaign_briefs", fn), encoding="utf-8").read()
            if f"`{campaign_id}`" in t:
                return t
        return ""

    def get_scopes(self, case_id):
        self._log("get_scopes", case_id=case_id)
        return self._q("case_scopes", "select * from case_scopes where case_id=?", case_id)

    def get_deliveries(self, scope_ids):
        self._log("get_deliveries", scope_ids=list(scope_ids))
        if not scope_ids:
            return []
        m = ",".join("?" * len(scope_ids))
        return self._q("delivery_report", f"select * from delivery_report where scope_id in ({m}) order by delivery_id", *scope_ids)

    def _by_delivery(self, db, table, ids):
        if not ids:
            return []
        m = ",".join("?" * len(ids))
        return self._q(db, f"select * from {table} where delivery_id in ({m})", *ids)

    def get_outcomes(self, ids):
        self._log("get_outcomes", n=len(ids))
        return self._by_delivery("outcome_reports", "outcome_reports", ids)

    def get_secondary(self, ids):
        self._log("get_secondary", n=len(ids))
        return self._by_delivery("secondary_reports", "secondary_reports", ids)

    def get_video_segments(self, ids):
        self._log("get_video_segments", n=len(ids))
        return self._by_delivery("video_segment_metrics", "video_segment_metrics", ids)

    def get_ab_tests(self, ids):
        self._log("get_ab_tests", n=len(ids))
        return self._by_delivery("ab_tests", "ab_tests", ids)

    def get_ab_test_by_id(self, comparison_ids):
        if not comparison_ids:
            return []
        m = ",".join("?" * len(comparison_ids))
        return self._q("ab_tests", f"select * from ab_tests where comparison_id in ({m})", *comparison_ids)

    def get_ad_limits(self, scope_ids):
        self._log("get_ad_limits", scope_ids=list(scope_ids))
        if not scope_ids:
            return []
        m = ",".join("?" * len(scope_ids))
        return self._q("ad_limits", f"select * from ad_limits where scope_id in ({m})", *scope_ids)

    def get_ads(self, ad_ids):
        self._log("get_ads", ad_ids=list(ad_ids))
        if not ad_ids:
            return {}
        m = ",".join("?" * len(ad_ids))
        return {r["ad_id"]: r for r in self._q("ads", f"select * from ads where ad_id in ({m})", *ad_ids)}


def load_requests(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
