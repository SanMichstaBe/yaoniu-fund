"""
Local history storage for successful fund-analysis runs.
"""

import uuid
from datetime import datetime

from yaoniu_fund.infrastructure.storage.json_store import DataFileError, load_json_file, update_json_file


class AnalysisHistoryManager:
    """Persist compact analysis summaries to a local JSON file."""

    def __init__(self, data_file="analysis_history.json", max_records=200):
        self.data_file = data_file
        self.max_records = max_records
        self._deleted_ids = set()
        self.data = self._load_data()

    def _load_data(self):
        data = load_json_file(self.data_file, {"records": []}, strict=True)
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return data
        raise DataFileError(self.data_file, "分析历史结构无效")

    def _save_data(self):
        local = list(self.data.get("records", []))
        deleted_ids = set(self._deleted_ids)

        def merge(current):
            if not isinstance(current, dict) or not isinstance(current.get("records"), list):
                raise DataFileError(self.data_file, "分析历史结构无效")
            order = []
            by_id = {}
            for record in current["records"] + local:
                record_id = str(record.get("id") or "")
                if not record_id or record_id in deleted_ids:
                    continue
                if record_id not in by_id:
                    order.append(record_id)
                by_id[record_id] = record
            return {**current, **self.data, "records": [by_id[key] for key in order][-self.max_records :]}

        self.data = update_json_file(self.data_file, {"records": []}, merge, strict=True)
        self._deleted_ids.clear()

    def add_record(
        self,
        fund_result,
        signal_analysis=None,
        portfolio_risk=None,
        final_decision=None,
        existing_holding=False,
        planned_amount=0,
        ai_explanation=None,
    ):
        """Add one successful analysis summary and return the saved record."""
        now = datetime.now()
        fund_result = fund_result or {}
        portfolio_risk = portfolio_risk or {}
        final_decision = final_decision or {}
        ai_explanation = ai_explanation or {}
        reasons = final_decision.get("reasons") or []

        record = {
            "id": now.strftime("%Y%m%d%H%M%S%f") + "-" + uuid.uuid4().hex[:8],
            "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "fund_code": str(fund_result.get("code", "")).strip(),
            "fund_name": fund_result.get("name") or "N/A",
            # NAV stats only — local score/grade/tech labels no longer primary fields
            "annual_return": fund_result.get("annual_return"),
            "max_drawdown": fund_result.get("max_drawdown"),
            "sharpe": fund_result.get("sharpe"),
            "final_action": final_decision.get("action", "N/A"),
            "final_reason": self._first_text(reasons) or final_decision.get("allocation", "N/A"),
            "existing_holding": bool(existing_holding),
            "planned_amount": planned_amount,
            "ai_summary": ai_explanation.get("summary", ""),
            # Kept for old records compatibility; new writes leave empty
            "score": None,
            "grade": "N/A",
            "tech_signal": "N/A",
            "action": "N/A",
            "signal_action": "N/A",
            "portfolio_action": "N/A",
        }

        self.data["records"].append(record)
        self.data["records"] = self.data["records"][-self.max_records :]
        self._save_data()
        return record

    def list_records(self, fund_code=None, limit=None):
        """Return records newest first, optionally filtered by fund code."""
        self.data = self._load_data()
        records = list(reversed(self.data.get("records", [])))
        if fund_code:
            target = str(fund_code).strip()
            records = [record for record in records if record.get("fund_code") == target]
        if limit is not None:
            records = records[:limit]
        return records

    def delete_record(self, record_id):
        """Delete one record by id. Returns True when a record was removed."""
        before = len(self.data.get("records", []))
        self.data["records"] = [record for record in self.data.get("records", []) if record.get("id") != record_id]
        deleted = len(self.data["records"]) != before
        if deleted:
            self._deleted_ids.add(str(record_id))
            self._save_data()
        return deleted

    def clear(self):
        """Remove all history records."""
        self._deleted_ids.update(str(item.get("id") or "") for item in self.data.get("records", []))
        self.data = {"records": []}
        self._save_data()

    @staticmethod
    def _first_text(items):
        if not items:
            return ""
        first = items[0]
        return str(first) if first is not None else ""
