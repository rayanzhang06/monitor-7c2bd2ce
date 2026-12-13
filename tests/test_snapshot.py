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

    def test_optional_diagnostics(self):
        data = self.snapshot
        end = data['freshness']['data_end']
        rows = [dict(asset=key, raw_end_date=end, ffill_sessions=0) for key in validator.ASSETS]
        rows[0].update(raw_end_date='2025-01-02', ffill_sessions=1)
        inputs = dict(gold_date=end, rate_date=end)
        sources = data['sources'] = dict(aligned_session=end, assets=rows, has_ffill=True, g3_inputs=inputs)
        health = data['health'] = dict(as_of=end, calibrated=False, note='描述', drawdown_pct=-1,
                                       return_12m_pct=None, volatility_60d_pct=None)
        g3 = data['rev14']['g3']
        g3.update(inputs, gold_usd=3000, momentum_6m_return_pct=5, momentum_6m_hurdle_pct=2,
                  momentum_6m_pass=True, momentum_12m_return_pct=1, momentum_12m_hurdle_pct=3,
                  momentum_12m_pass=False, momentum_score=.5, dgs2_pct=4, dff_pct=5,
                  dgs2_minus_dff_pct=-1, fed_score=1, annualized_gold_volatility_pct=25,
                  volatility_multiplier=.8)
        validator.validate_display(data)
        for obj, key, bad in (
            (sources, 'has_ffill', False), (sources, 'aligned_session', '2025-01-02'),
            (rows[0], 'asset', rows[1]['asset']), (rows[0], 'ffill_sessions', True),
            (rows[0], 'ffill_sessions', 0), (rows[1], 'ffill_sessions', 1),
            (inputs, 'rate_date', '2099-01-01'), (g3, 'gold_date', '2025-02-30'),
            (g3, 'fed_score', True), (g3, 'momentum_score', .1), (g3, 'momentum_6m_pass', 1),
            (g3, 'volatility_multiplier', 0), (health, 'calibrated', 0),
            (health, 'return_12m_pct', '1'), (health, 'volatility_60d_pct', -1),
            (health, 'drawdown_pct', .1), (health, 'note', ''),
        ):
            with self.subTest(key=key, bad=bad):
                old, obj[key] = obj[key], bad
                with self.assertRaises(ValueError):
                    validator.validate_display(data)
                obj[key] = old
        del g3['momentum_score']
        with self.assertRaises(ValueError):
            validator.validate_display(data)

    def test_sixth_model_asset_is_not_a_public_account_authorization(self):
        data = copy.deepcopy(self.snapshot)
        data["authority"]["revision"] = 15
        data.pop("rev14", None)
        data.pop("b0", None)
        data["asset_ids"] = sorted(validator.ASSETS) + ["extra"]
        data["allocation"]["items"].append({"asset": "extra", "label": "额外资产", "weight_pct": 0})
        if "sources" in data:
            data["sources"]["assets"].append({
                "asset": "extra",
                "label": "额外资产",
                "symbol": "EXTRA",
                "source": "test",
                "raw_end_date": data["freshness"]["data_end"],
                "ffill_sessions": 0,
            })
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
