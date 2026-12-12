import copy
import importlib.util
import json
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('validator', ROOT / 'validate.py')
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = json.loads((ROOT / 'site/snapshot.json').read_text())
        self.calendar = json.loads((ROOT / 'site/calendar.json').read_text())
        self.now = datetime.fromisoformat(self.snapshot['publication']['published_at'])

    def test_sixth_model_asset_is_not_a_public_account_authorization(self):
        data = copy.deepcopy(self.snapshot)
        data["authority"]["revision"] = 15
        data.pop("rev14", None)
        data.pop("b0", None)
        data["asset_ids"] = sorted(validator.ASSETS) + ["extra"]
        data["allocation"]["items"].append({"asset": "extra", "label": "额外资产", "weight_pct": 0})
        perf = data["performance"]
        perf["assets"]["extra"] = copy.deepcopy(perf["assets"]["gold"])
        for horizon in perf["horizons"].values():
            for point in horizon["points"]:
                if point.get("position_pct"):
                    point["position_pct"]["extra"] = 0
        with self.assertRaisesRegex(ValueError, "approved account"):
            validator.validate_display(data)
        data.update(account=None, visibility="model_only")
        validator.validate_display(data)
        data["asset_ids"].append("extra")
        with self.assertRaisesRegex(ValueError, "declared assets"):
            validator.validate_display(data)

    def test_actual_publication_is_valid(self):
        validator.validate(self.snapshot, self.calendar, self.now)

    def test_rev14_history_is_a_separate_model_only_preview(self):
        history = json.loads((ROOT / 'site/rev14-history.json').read_text())
        validator.validate_history(history)
        with self.assertRaisesRegex(ValueError, 'original freshness gate'):
            validator.validate(history, self.calendar)
        bad = copy.deepcopy(history)
        bad['freshness']['status'] = 'passed'
        with self.assertRaisesRegex(ValueError, 'separate historical Rev14'):
            validator.validate_history(bad)

    def test_historical_account_update_preserves_verified_model(self):
        previous = copy.deepcopy(self.snapshot)
        previous.pop('account_publication', None)
        candidate = copy.deepcopy(previous)
        candidate['account_publication'] = {
            'mode': 'historical_observation', 'published_at': datetime.now().astimezone().isoformat(),
        }
        candidate['account']['status'] = 'stale'
        candidate['account']['max_abs_deviation_pct'] = None
        for row in candidate['account']['rows']:
            row.update(model_amount=None, model_weight_pct=None, deviation_pp=None)
        validation_time = validator.validation_time(candidate, previous)
        self.assertEqual(validation_time, self.now)
        validator.validate(candidate, self.calendar, validation_time)

        wrong_model = copy.deepcopy(candidate)
        wrong_model['authority']['run_id'] = 'changed'
        with self.assertRaisesRegex(ValueError, 'changed the published model'):
            validator.validation_time(wrong_model, previous)
        candidate['account']['status'] = 'current'
        with self.assertRaisesRegex(ValueError, 'must be a historical observation'):
            validator.validation_time(candidate, previous)

    def test_authority_failure_is_rejected(self):
        self.snapshot['authority']['status'] = 'failed'
        with self.assertRaisesRegex(ValueError, 'authority'):
            validator.validate(self.snapshot, self.calendar, self.now)

    def test_old_data_cannot_be_relabelled_daily(self):
        self.snapshot['publication']['mode'] = 'daily'
        with self.assertRaises(ValueError):
            validator.validate(self.snapshot, self.calendar, datetime.fromisoformat('2099-01-01T00:00:00+00:00'))

    def test_account_inconsistency_is_rejected(self):
        self.snapshot['account']['total_value'] += 100
        with self.assertRaisesRegex(ValueError, 'inconsistent holdings'):
            validator.validate(self.snapshot, self.calendar, self.now)

    def test_plan_is_rejected(self):
        self.snapshot['account']['plan_id'] = 'must-not-publish'
        with self.assertRaisesRegex(ValueError, 'account plan'):
            validator.validate(self.snapshot, self.calendar, self.now)

    def test_private_metadata_is_rejected(self):
        self.snapshot['source'] = '/Users/example/private-file'
        with self.assertRaisesRegex(ValueError, 'private metadata'):
            validator.validate(self.snapshot, self.calendar, self.now)

    def test_overlay_misalignment_is_rejected(self):
        self.snapshot['performance']['assets']['gold']['horizons']['1Y']['points'][0]['date'] = '1900-01-01'
        with self.assertRaisesRegex(ValueError, 'overlay dates'):
            validator.validate(self.snapshot, self.calendar, self.now)

    def test_current_model_accepts_explicit_stale_holdings_without_comparison(self):
        self.snapshot['publication']['mode'] = 'daily'
        self.snapshot['account']['status'] = 'stale'
        self.snapshot['account']['max_abs_deviation_pct'] = None
        for row in self.snapshot['account']['rows']:
            row.update(model_amount=None, model_weight_pct=None, deviation_pp=None)
        self.snapshot['account']['valuation_date'] = '2026-09-01'
        self.now = datetime.fromisoformat(self.snapshot['freshness']['data_end']+'T08:00:00+00:00')
        validator.validate(self.snapshot, self.calendar, self.now)

    def test_model_only_publication_is_valid(self):
        self.snapshot['publication']['mode'] = 'daily'
        self.snapshot['account'] = None
        self.snapshot['visibility'] = 'model_only'
        self.now = datetime.fromisoformat(self.snapshot['freshness']['data_end']+'T08:00:00+00:00')
        validator.validate(self.snapshot, self.calendar, self.now)


if __name__ == '__main__':
    unittest.main()
