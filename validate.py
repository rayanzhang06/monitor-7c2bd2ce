"""Validate the static publication without accessing any account or market source."""
import argparse
import json
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

ASSETS = {'cni_growth', 'cni_value', 'nasdaq', 'china_bond_composite', 'gold'}
FORBIDDEN = ('/Users/', '/private/', 'tzzb.10jqka.com.cn', 'Ii8kkCY', 'Bearer ',
             'ghp_', 'gho_', 'github_pat_', 'PRIVATE KEY', 'runner_token',
             'dispatch_token', 'client_secret', 'run_manifest_path')


def finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def check_date(value, end):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value) or value > end:
        raise ValueError('invalid observation date')
    datetime.fromisoformat(value)


def check_inputs(inputs, end):
    if not isinstance(inputs, dict):
        raise ValueError('invalid G3 inputs')
    for key in ('gold_date', 'rate_date'):
        check_date(inputs.get(key), end)


def validate_diagnostics(snapshot, assets, end):
    if 'sources' in snapshot:
        sources = snapshot['sources']
        if (not isinstance(sources, dict) or sources.get('aligned_session') != end
                or type(sources.get('has_ffill')) is not bool):
            raise ValueError('invalid source alignment')
        rows = sources.get('assets')
        if (not isinstance(rows, list) or len(rows) != len(assets)
                or any(not isinstance(row, dict) or not isinstance(row.get('asset'), str) for row in rows)
                or {row['asset'] for row in rows} != assets):
            raise ValueError('invalid source assets')
        for row in rows:
            check_date(row.get('raw_end_date'), end)
            count = row.get('ffill_sessions')
            if type(count) is not int or count < 0 or (count == 0) != (row['raw_end_date'] == end):
                raise ValueError('invalid forward fill')
        if sources['has_ffill'] != any(row['ffill_sessions'] > 0 for row in rows):
            raise ValueError('inconsistent forward fill')
        if sources.get('g3_inputs') is not None:
            check_inputs(sources['g3_inputs'], end)

    if 'health' in snapshot:
        health = snapshot['health']
        if (not isinstance(health, dict) or health.get('as_of') != end
                or type(health.get('calibrated')) is not bool
                or not isinstance(health.get('note'), str) or not health['note'].strip()
                or not finite(health.get('drawdown_pct')) or health['drawdown_pct'] > .01):
            raise ValueError('invalid model health')
        for key in ('volatility_60d_pct', 'return_12m_pct'):
            if key not in health or (health[key] is not None and not finite(health[key])):
                raise ValueError('invalid model metric')
        if health['volatility_60d_pct'] is not None and health['volatility_60d_pct'] < 0:
            raise ValueError('negative volatility')

    g3 = snapshot.get('rev14', {}).get('g3', {})
    if set(g3) - {'gold_pct', 'volatility_days'}:
        check_inputs(g3, end)
        numbers = ('gold_usd', 'momentum_6m_return_pct', 'momentum_6m_hurdle_pct',
                   'momentum_12m_return_pct', 'momentum_12m_hurdle_pct', 'momentum_score',
                   'dgs2_pct', 'dff_pct', 'dgs2_minus_dff_pct', 'fed_score',
                   'annualized_gold_volatility_pct', 'volatility_multiplier')
        if (not all(finite(g3.get(key)) for key in numbers)
                or any(type(g3.get(key)) is not bool for key in ('momentum_6m_pass', 'momentum_12m_pass'))
                or g3['fed_score'] not in (0, 1) or g3['momentum_score'] not in (0, .5, 1)
                or g3['annualized_gold_volatility_pct'] <= 0 or g3['volatility_multiplier'] <= 0):
            raise ValueError('invalid G3 diagnostics')


def validate_display(snapshot):
    encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
    if any(value in encoded for value in FORBIDDEN):
        raise ValueError('private metadata in snapshot')
    if snapshot['schema_version'] != 'portfolio.monitor_snapshot.v3':
        raise ValueError('unsupported schema')
    authority = snapshot['authority']
    if (authority['status'], authority['framework'], authority['framework_version'], authority['runtime']) != (
        'passed', 'NautilusTrader', '1.230.0', 'BacktestNode+ParquetDataCatalog'
    ) or not authority.get('run_id'):
        raise ValueError('authority failed')
    freshness = snapshot['freshness']
    declared = snapshot.get('asset_ids', sorted(ASSETS))
    if not isinstance(declared, list) or not declared or any(
        not isinstance(key, str) or not re.fullmatch('[A-Za-z][A-Za-z_0-9]*', key)
        or key in ('cash', 'non_strategy') for key in declared
    ):
        raise ValueError('invalid asset declaration')
    assets = set(declared)
    items = snapshot['allocation']['items']
    if (len(assets) != len(declared) or len(items) != len(assets)
            or {row['asset'] for row in items} != assets
            or (authority['revision'] in (12, 13, 14) and assets != ASSETS)):
        raise ValueError('allocation differs from declared assets')
    validate_diagnostics(snapshot, assets, freshness['data_end'])
    details = snapshot.get('rev14', {})
    if (details or authority['revision'] == 14) and set(details.get('weights', {})) != assets:
        raise ValueError('missing strategy weights')
    if authority['revision'] == 16:
        a, g = details.get('a2', {}), details.get('g3', {})
        vote = a.get('vote_score')
        if (assets != ASSETS or a.get('vote_days') != 20 or 'vote_score' not in a
                or a.get('state') not in ('neutral', 'growth', 'value')
                or (vote is not None) != (a['state'] == 'neutral')
                or (vote is not None and (type(vote) is not int or abs(vote) > 210))
                or any(not finite(g.get(k)) or not 0 <= g[k] <= 100
                       for k in ('rate_gold_pct', 'momentum_gold_pct', 'gold_pct'))
                or abs(g['gold_pct'] - (g['rate_gold_pct'] + g['momentum_gold_pct']) / 2) > 1e-7):
            raise ValueError('invalid Order diagnostics')
    account = snapshot['account']
    if account is None:
        if snapshot.get('visibility') != 'model_only':
            raise ValueError('missing account must be model_only')
    else:
        if account['confirmation_status'] != 'unconfirmed' or account['account_name'] != '华宝':
            raise ValueError('unconfirmed Huabao monitor observation required')
        if account.get('status') not in ('current', 'stale'):
            raise ValueError('account freshness status required')
        if any(account.get(key) is not None for key in ('plan_id', 'plan_status', 'account_action', 'net_trade_amount')):
            raise ValueError('account plan must not be published')
        rows = account['rows']
        if assets != ASSETS or len(rows) != len(assets) or {row['asset'] for row in rows} != ASSETS:
            raise ValueError('only approved account assets can be displayed')
        for row in rows:
            if any(row.get(key) is not None for key in ('action', 'trade_amount', 'plan_target_amount')):
                raise ValueError('trade plan in monitor row')
        amounts = [float(row['actual_amount']) for row in rows] + [float(account['cash_amount']), float(account['non_strategy_amount'])]
        total = float(account['total_value'])
        if not math.isfinite(total) or total <= 0 or any(not math.isfinite(x) or x < 0 for x in amounts) or abs(sum(amounts)-total) > .02:
            raise ValueError('inconsistent holdings')
        if account['status'] == 'stale':
            if not account.get('valuation_date') or not account.get('observed_at'):
                raise ValueError('historical holding dates required')
            if account.get('max_abs_deviation_pct') is not None or any(
                row.get(key) is not None for row in rows for key in ('model_amount', 'model_weight_pct', 'deviation_pp')
            ):
                raise ValueError('stale holdings must not imply current comparison')
    if set(snapshot['performance']['assets']) != assets:
        raise ValueError('missing overlay asset')
    for key, horizon in snapshot['performance']['horizons'].items():
        if horizon['end_date'] != freshness['data_end'] or len(horizon['points']) < 2:
            raise ValueError('inconsistent model chart dates')
        invested = False
        for point in horizon['points']:
            weights = point.get('position_pct')
            if weights is None:
                if invested:
                    raise ValueError('position history is missing after first model position')
                continue
            if set(weights) != assets or any(
                type(value) not in (float, int) or not math.isfinite(value) or not 0 <= value <= 100
                for value in weights.values()
            ) or abs(sum(weights.values()) - 100) > .01:
                raise ValueError('invalid model position history')
            invested = True
        if invested and details and any(
            abs(horizon['points'][-1]['position_pct'][asset] - row['model_position_pct']) > .01
            for asset, row in snapshot['rev14']['weights'].items()
        ):
            raise ValueError('position history ends at a different model allocation')
        for asset in snapshot['performance']['assets'].values():
            if [p['date'] for p in asset['horizons'][key]['points']] != [p['date'] for p in horizon['points']]:
                raise ValueError('asset overlay dates do not match model')


def validate_history(snapshot):
    validate_display(snapshot)
    fresh = snapshot['freshness']
    if (
        snapshot['authority']['revision'] != 14
        or not snapshot.get('rev14', {}).get('weights')
        or snapshot['visibility'] != 'model_only'
        or snapshot['account'] is not None
        or 'publication' in snapshot
        or 'account_publication' in snapshot
        or fresh['status'] != 'historical'
        or fresh['data_end'] != fresh['effective_session']
        or not fresh['data_end'] < fresh['required_session']
    ):
        raise ValueError('separate historical Rev14 preview required')


def validate(snapshot, calendar, now=None):
    validate_display(snapshot)
    now = now or datetime.now(timezone.utc)
    freshness = snapshot['freshness']
    if freshness['data_end'] != freshness['required_session']:
        raise ValueError('snapshot did not pass original freshness gate')
    account = snapshot['account']
    publication = snapshot['publication']
    mode = publication['mode']
    if mode not in ('daily', 'weekly', 'weekly_baseline', 'migration'):
        raise ValueError('unknown publication mode')
    if mode == 'migration':
        if publication.get('source_commit') != '1b5f485c3aadf3ee551145dcb4d9999012a2792b':
            raise ValueError('migration must identify the inspected live source')
    else:
        as_of = now
        if mode == 'weekly':
            as_of = datetime.fromisoformat(publication['published_at'])
            local = as_of.astimezone(timezone(timedelta(hours=8)))
            if local.weekday() != 6 or local.hour < 9 or as_of > now:
                raise ValueError('weekly publication is outside the Sunday update window')
        elif mode == 'weekly_baseline':
            as_of = datetime.fromisoformat(publication['source_published_at'])
            published = datetime.fromisoformat(publication['published_at'])
            if (not as_of.tzinfo or not published.tzinfo or not as_of <= published <= now
                    or re.fullmatch(r'[a-f0-9]{40}', publication['source_commit']) is None
                    or re.fullmatch(r'[a-f0-9]{64}', publication['source_snapshot_sha256']) is None
                    or (account and account['status'] != 'stale')):
                raise ValueError('weekly baseline must retain the archived publication and historical holdings')
        closes = [item for item in calendar['closes'] if datetime.fromisoformat(item['close']) <= as_of]
        if not closes or as_of.date().isoformat() > calendar['valid_until']:
            raise ValueError('calendar unavailable')
        required = closes[-1]['date']
        if freshness['data_end'] != required:
            raise ValueError('snapshot is stale at its publication')
        if mode in ('weekly', 'weekly_baseline'):
            weekly = snapshot.get('weekly') or snapshot.get('rev14', {})
            if weekly.get('target_date') != required or any(
                snapshot['rev14'].get(key) != weekly.get(key)
                for key in ('target_date', 'next_weekly_update') if 'rev14' in snapshot
            ):
                raise ValueError('weekly target and published model end on different dates')
            week_end = datetime.fromisoformat(required)
            later = next(item for item in calendar['closes'] if item['date'] > required)
            next_day = datetime.fromisoformat(later['date'])
            if next_day.isocalendar()[:2] == week_end.isocalendar()[:2]:
                raise ValueError('publication requires the last XSHG session of the week')
            if mode == 'weekly' and required < (local.date() - timedelta(days=6)).isoformat():
                raise ValueError('no XSHG session in the publication week')
            next_sunday = next_day + timedelta(days=6 - next_day.weekday())
            expected_update = next_sunday.replace(hour=9, tzinfo=timezone(timedelta(hours=8)))
            if datetime.fromisoformat(weekly['next_weekly_update']) != expected_update:
                raise ValueError('incorrect next weekly update')
            if mode == 'weekly_baseline' and published >= expected_update:
                raise ValueError('weekly baseline must be published before the next regular update')
        if account and account['status'] == 'current':
            age = (as_of - datetime.fromisoformat(account['observed_at'])).total_seconds()
            if account['valuation_date'] != required or not 0 <= age <= 86400:
                raise ValueError('current holding is stale')
    return snapshot


def validation_time(snapshot, previous, now=None):
    """Retain the verified model when publishing display-only historical holdings."""
    if previous is None:
        return None
    original_time = datetime.fromisoformat(previous['publication']['published_at'])
    if snapshot == previous:
        return original_time
    account_publication = snapshot.get('account_publication')
    if not account_publication:
        return None
    account_keys = {'account', 'account_publication', 'visibility'}
    if {k: v for k, v in snapshot.items() if k not in account_keys} != {
        k: v for k, v in previous.items() if k not in account_keys
    }:
        raise ValueError('account-only update changed the published model')
    account = snapshot.get('account') or {}
    if (
        set(account_publication) != {'mode', 'published_at'}
        or account_publication['mode'] != 'historical_observation'
        or snapshot.get('visibility') != 'account_overlay'
        or account.get('status') != 'stale'
        or account.get('confirmation_status') != 'unconfirmed'
    ):
        raise ValueError('account-only update must be a historical observation')
    observed_at = datetime.fromisoformat(account['observed_at'])
    published_at = datetime.fromisoformat(account_publication['published_at'])
    now = now or datetime.now(timezone.utc)
    if observed_at.tzinfo is None or published_at.tzinfo is None or not (
        observed_at <= published_at <= now and original_time <= published_at
    ):
        raise ValueError('account-only update has an invalid observation or publication time')
    return original_time


def validate_rebalance(plan, calendar, *, now=None):
    now = now or datetime.now(timezone.utc)
    if set(plan) != {'run_id', 'signal_date', 'holding_date', 'confirmed_at',
                     'valid_until', 'status', 'rows'}:
        raise ValueError('unexpected rebalance display fields')
    if (not re.fullmatch(r'[a-f0-9]{24}', plan['run_id'])
            or plan['status'] not in ('pending', 'satisfied')
            or plan['signal_date'] != plan['holding_date']):
        raise ValueError('invalid rebalance identity or status')
    signal_date = datetime.fromisoformat(plan['signal_date']).date().isoformat()
    close = next((entry['close'] for entry in calendar['closes']
                  if entry['date'] > signal_date), None)
    declared_end = datetime.fromisoformat(plan['valid_until'])
    confirmed = datetime.fromisoformat(plan['confirmed_at'])
    if (confirmed.tzinfo is None or declared_end.tzinfo is None
            or not confirmed < declared_end or confirmed > now
            or (close is not None and
                any(entry['date'] == signal_date for entry in calendar['closes']) and
                declared_end != datetime.fromisoformat(close))):
        raise ValueError('invalid rebalance confirmation or expiry')
    rows = plan['rows']
    if len(rows) != len(ASSETS) or {row['asset'] for row in rows} != ASSETS:
        raise ValueError('complete rebalance display required')
    if any(set(row) != {'asset', 'amount'}
           or type(row['amount']) not in (int, float)
           or not math.isfinite(row['amount']) for row in rows):
        raise ValueError('invalid rebalance display amounts')
    if any(row['amount'] for row in rows) != (plan['status'] == 'pending'):
        raise ValueError('rebalance display amounts do not match status')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous-snapshot', type=Path, help='Verify any retained model against the preceding published snapshot.')
    args = parser.parse_args()
    site = Path(__file__).resolve().parent / 'site'
    expected = {'index.html', 'snapshot.json', 'calendar.json', 'freshness.js', '.nojekyll', 'rev14-history.json'}
    rebalance_path = site / 'pending-rebalance.json'
    if rebalance_path.exists():
        expected.add(rebalance_path.name)
    if {p.name for p in site.iterdir()} != expected or any(p.is_symlink() for p in site.iterdir()):
        raise ValueError('unexpected public file')
    for path in site.iterdir():
        if path.stat().st_size > 5_000_000:
            raise ValueError('unexpected publication size')
        if any(value in path.read_text() for value in FORBIDDEN):
            raise ValueError('private content in publication')
    html = (site / 'index.html').read_text()
    if '/api/' in html or 'chatgpt.site' in html:
        raise ValueError('old backend dependency')
    snapshot = json.loads((site / 'snapshot.json').read_text())
    calendar = json.loads((site / 'calendar.json').read_text())
    previous = json.loads(args.previous_snapshot.read_text()) if args.previous_snapshot else None
    validate(snapshot, calendar, validation_time(snapshot, previous))
    if rebalance_path.is_file():
        validate_rebalance(json.loads(rebalance_path.read_text()), calendar)
    validate_history(json.loads((site / 'rev14-history.json').read_text()))
    print(json.dumps({'status':'passed', 'mode':snapshot['publication']['mode'], 'data_end':snapshot['freshness']['data_end']}))


if __name__ == '__main__':
    main()
