const test = require('node:test');
const assert = require('node:assert/strict');
const { assessFreshness, rebalanceState } = require('../site/freshness.js');
const calendar = { valid_until: '2026-09-30', closes: [
  { date: '2026-09-17', close: '2026-09-17T07:00:00Z' },
  { date: '2026-09-18', close: '2026-09-18T07:00:00Z' },
  { date: '2026-09-21', close: '2026-09-21T07:00:00Z' }
] };
const snapshot = { authority: {status:'passed'}, freshness:{status:'passed',data_end:'2026-09-18',required_session:'2026-09-18'}, account:{valuation_date:'2026-09-18',observed_at:'2026-09-19T00:00:00Z'} };
test('weekend uses Friday close, not previous natural day', () => {
  assert.equal(assessFreshness(snapshot, calendar, new Date('2026-09-19T01:00:00Z')).isFresh, true);
});
test('old captured freshness cannot keep a page green', () => {
  const state = assessFreshness(snapshot, calendar, new Date('2026-09-21T08:00:00Z'));
  assert.equal(state.isFresh, false);
  assert.equal(state.required, '2026-09-21');
});
test('expired calendar cannot imply freshness', () => {
  assert.equal(assessFreshness(snapshot, calendar, new Date('2026-10-01T00:00:00Z')).isFresh, false);
});
test('T+1 deadline does not expire a successful morning update at market close', () => {
  const morning = {...snapshot, freshness:{data_end:'2026-09-17'},account:{status:'current',valuation_date:'2026-09-17',observed_at:'2026-09-18T00:00:00Z'}};
  const state = assessFreshness(morning, calendar, new Date('2026-09-18T07:01:00Z'));
  assert.equal(state.modelOnSchedule, true);
  assert.equal(state.modelFresh, false); // Production authority freshness is NOT relaxed.
  assert.equal(state.modelOverdue, false);
});
test('weekly publication retains the same snapshot through trading days', () => {
  const weekly = {...snapshot, publication:{mode:'weekly'}, account:{...snapshot.account,status:'current'},
    rev14:{target_date:'2026-09-18',next_weekly_update:'2026-09-27T09:00:00+08:00'}};
  assert.equal(assessFreshness(weekly, calendar, new Date('2026-09-25T08:00:00Z')).isFresh, true);
  assert.equal(assessFreshness(weekly, calendar, new Date('2026-09-27T01:00:00Z')).isFresh, false);
});
test('the last published week can seed the weekly view without fresh account data', () => {
  const baseline = {...snapshot, publication:{mode:'weekly_baseline'}, account:{...snapshot.account,status:'stale'},
    rev14:{target_date:'2026-09-18',next_weekly_update:'2026-09-27T09:00:00+08:00'}};
  const displayed = assessFreshness(baseline, calendar, new Date('2026-09-23T09:00:00+08:00'));
  assert.equal(displayed.modelFresh, true);
  assert.equal(displayed.accountFresh, false);
});

test('rebalance status distinguishes active, expired and superseded plans', () => {
  const plan = {run_id:'week-1',signal_date:'2026-09-18',holding_date:'2026-09-18',status:'pending',rows:[{asset:'a',amount:1}],
    confirmed_at:'2026-09-20T01:00:00Z',valid_until:'2026-09-21T07:00:00Z'};
  const published = {allocation:{items:[{asset:'a'}]},authority:{run_id:'week-1'},freshness:{status:'passed',data_end:'2026-09-18'},
    publication:{mode:'weekly'},account:{valuation_date:'2026-09-18',observed_at:'2026-09-20T00:55:00Z'}};
  const now = new Date('2026-09-21T06:59:59Z');
  assert.equal(rebalanceState(plan, published, now), 'pending');
  assert.equal(rebalanceState({...plan,rows:[]}, published, now), 'invalid');
  assert.equal(rebalanceState({...plan,status:'unknown'}, published, now), 'invalid');
  assert.equal(rebalanceState(plan, published, new Date(plan.valid_until)), 'expired');
  assert.equal(rebalanceState(plan, {...published, authority:{run_id:'week-2'}}, now), 'model_changed');
  assert.equal(rebalanceState(plan, {...published, account:{...published.account,
    observed_at:'2026-09-20T02:00:00Z'}}, now), 'holding_changed');
});

test('weekly clock works without revision-specific details', () => {
  const data = {...snapshot, publication:{mode:'weekly'}, weekly:{
    target_date:'2026-09-18', next_weekly_update:'2026-09-27T09:00:00+08:00'}};
  assert.equal(assessFreshness(data, calendar, new Date('2026-09-23T09:00:00+08:00')).modelFresh, true);
  assert.equal(assessFreshness(data, calendar, new Date('2026-09-27T01:00:00Z')).modelFresh, false);
});

test('render the weekly model with six assets and no strategy-specific panels', async () => {
  const fs = require('node:fs');
  const vm = require('node:vm');
  const read = name => fs.readFileSync(__dirname + '/../site/' + name, 'utf8');
  const data = JSON.parse(read('rev14-history.json'));
  data.authority.revision = 15;
  data.weekly = {target_date:data.freshness.data_end, next_weekly_update:null};
  delete data.rev14;
  delete data.b0;
  data.allocation.items.push({asset:'extra', label:'第六项资产', weight_pct:0});
  data.performance.assets.extra = {...data.performance.assets.gold, label:'第六项资产'};
  for (const h of Object.values(data.performance.horizons)) {
    for (const pt of h.points) if (pt.position_pct) pt.position_pct.extra = 0;
  }
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) elements.set(id, {
      style:{}, previousElementSibling:{}, classList:{toggle(){}},
      addEventListener(){}, querySelector(){return {};}, setAttribute(){}, removeAttribute(){},
      closest(){return this;}
    });
    return elements.get(id);
  }
  const html = read('index.html');
  const js = html.split('<script>')[1].split('</script>')[0];
  vm.runInNewContext(js, {
    window:{assessFreshness, rebalanceState}, clearTimeout, setInterval(){},
    document:{getElementById:element, querySelectorAll(){return [];}, addEventListener(){}},
    fetch:async name => ({ok:true, json:async () => name.startsWith('calendar') ? calendar :
      name.startsWith('snapshot') ? data : null}),
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('refresh-feedback').textContent, '已加载已发布数据');
  assert.equal(element('b0-title').hidden, true);
  assert.equal(element('execution-title').hidden, true);
  assert.match(element('position-rows').innerHTML, /第六项资产/);
  assert.match(element('asset-toggles').innerHTML, /第六项资产/);
});
