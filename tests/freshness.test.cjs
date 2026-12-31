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
  assert.equal(element('transfer-gauge').hidden, true);
  assert.equal(element('gate-link').hidden, true);
  assert.match(element('position-rows').innerHTML, /第六项资产/);
  assert.match(element('asset-toggles').innerHTML, /第六项资产/);
});

async function preview() {
  const fs = require('node:fs');
  const vm = require('node:vm');
  const read = name => fs.readFileSync(__dirname + '/../site/' + name, 'utf8');
  const data = JSON.parse(read('rev14-history.json'));
  const date = data.freshness.data_end;
  let now = Date.parse(date + 'T08:00:00Z');
  class Clock extends Date {
    constructor(...args) { super(...(args.length ? args : [now])); }
    static now() { return now; }
  }
  data.publication = {mode:'weekly'};
  data.freshness.status = 'passed';
  data.weekly = {target_date:date, next_weekly_update:new Date(now + 86400000).toISOString()};
  data.account = {status:'current', valuation_date:date, confirmation_status:'unconfirmed',
    total_value:10000, cash_amount:1000, non_strategy_amount:0, max_abs_deviation_pct:2.37,
    rows:data.allocation.items.slice(0,3).map(({asset},i) => ({asset,deviation_pp:[2.37,-2.37,0][i]}))};
  const plan = {run_id:data.authority.run_id, signal_date:date, holding_date:date,
    confirmed_at:new Date(now).toISOString(), valid_until:new Date(now+60000).toISOString(),
    status:'pending', rows:data.allocation.items.map(({asset},i) => ({asset,amount:[12000,-7972.77][i] || 0}))};
  const nodes = new Map();
  function element(id) {
    if (!nodes.has(id)) nodes.set(id, {
      style:{}, previousElementSibling:{}, classList:{toggle(){}},
      addEventListener(name, fn){this['on'+name] = fn;},
      querySelector(){return {};}, setAttribute(key,value){this[key]=value;},
      removeAttribute(key){delete this[key];}, closest(){return this;}
    });
    return nodes.get(id);
  }
  const buttons = {};
  for (const [key,value] of Object.entries({horizon:'1Y',performanceView:'drawdown',returnScale:'log',asset:'gold'})) {
    const selector = '[data-' + key.replace(/[A-Z]/g, c => '-'+c.toLowerCase()) + ']';
    buttons[selector] = [Object.assign(element(key), {dataset:{[key]:value}})];
  }
  vm.runInNewContext(read('index.html').split('<script>')[1].split('</script>')[0], {
    Date:Clock, clearTimeout, setTimeout(){}, setInterval(){},
    window:{
      assessFreshness:(d,c) => assessFreshness(d,c,new Clock()),
      rebalanceState:(p,d) => rebalanceState(p,d,new Clock())
    },
    document:{getElementById:element, querySelectorAll:key => buttons[key] || [], addEventListener(){}},
    fetch:async name => ({ok:true, json:async () => name.startsWith('calendar') ?
      {...calendar,valid_until:'2099-01-01'} : name.startsWith('snapshot') ? data : plan})
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('refresh-feedback').textContent, '已加载已发布数据');
  return {element, data, reload:element('manual-refresh').onclick, advance:ms => {now += ms;}};
}

test('negative currency puts the sign before the yuan symbol', async () => {
  const {element} = await preview();
  assert.match(element('rebalance-rows').innerHTML, /-¥7,972\.77/);
});

test('chart controls and inspection survive unchanged and revised snapshots', async () => {
  const {element, data, reload} = await preview();
  for (const id of ['horizon','performanceView','returnScale','asset']) element(id).onclick();
  element('performance-chart').onkeydown({key:'Home', preventDefault(){}});
  const date = data.performance.horizons['1Y'].points[0].date;
  element('position-rows').innerHTML = 'unchanged';
  await reload();
  assert.match(element('refresh-feedback').textContent, /已核对最新快照/);
  assert.equal(element('position-rows').innerHTML, 'unchanged');
  data.generated_at = 'updated';
  await reload();
  assert.equal(element('performance-inspect-date').textContent,date);
  for (const id of ['horizon','performanceView','returnScale']) assert.equal(element(id)['aria-pressed'],'true');
  assert.match(element('asset-toggles').innerHTML,/data-asset="gold" aria-pressed="true"/);
  assert.match(element('overlays').innerHTML,/累计收益 \/ 回撤/);
  delete data.performance.assets.gold;
  delete data.performance.horizons['1Y'];
  await reload();
  assert.equal(element('horizon')['aria-pressed'],'false');
  assert.equal(element('overlays').hidden,true);
});

test('stale observations suppress both deviation and maximum even with populated values', async () => {
  const {element,data,reload} = await preview();
  assert.equal(element('holdings')['data-account'],'current');
  assert.match(element('position-rows').innerHTML,/class="positive">\+2\.37 pp/);
  assert.match(element('position-rows').innerHTML,/class="negative">-2\.37 pp/);
  assert.match(element('position-rows').innerHTML,/class="missing">[+]?0\.00 pp/);
  assert.match(element('account-cash').textContent,/最大单项偏差/);
  data.account.status = 'stale';
  await reload();
  assert.equal(element('holdings')['data-account'],'historical');
  assert.match(element('account-status').textContent,/暂停偏差对比/);
  assert.doesNotMatch(element('position-rows').innerHTML,/2\.37 pp/);
  assert.match(element('position-rows').innerHTML,/相对目标偏差<\/span><span class="missing">—/);
  assert.doesNotMatch(element('account-cash').textContent,/最大单项偏差/);
  data.account = null;
  await reload();
  assert.equal(element('holdings')['data-account'],'missing');
  assert.equal(element('observed-key').hidden,true);
  assert.equal(element('account-summary').innerHTML,'');
});

test('overview reflects the supplied transfer and hides the gauge on initial build', async () => {
  const {element,data,reload} = await preview();
  const execution = data.rev14.execution;
  Object.assign(execution, {transfer_pct:7.25, threshold_pct:5, reason:'execution_filter_pass'});
  await reload();
  assert.equal(element('transfer-gauge').hidden,false);
  assert.equal(element('gauge-value').textContent,'7.25%');
  assert.equal(element('gauge-value').textContent,element('gate-value').textContent);
  assert.match(element('gauge-limit').textContent,/5%/);
  execution.reason = 'initial_build';
  await reload();
  assert.equal(element('transfer-gauge').hidden,true);
});

test('pending plan expands with totals and expires without a content change', async () => {
  const {element,reload,advance} = await preview();
  assert.equal(element('plan').open,true);
  assert.match(element('rebalance-kpis').innerHTML,/买入合计.*¥12,000\.00/);
  assert.match(element('rebalance-kpis').innerHTML,/卖出合计.*¥7,972\.77/);
  assert.match(element('rebalance-kpis').innerHTML,/净资金流.*¥4,027\.23/);
  advance(60000);
  await reload();
  assert.equal(element('plan').open,false);
  assert.equal(element('rebalance-kpis').hidden,true);
  assert.match(element('rebalance-note').textContent,/已过有效期/);
  assert.match(element('rebalance-rows').innerHTML,/历史卖出/);
});

test('optional diagnostics follow snapshot changes and distinguish aligned and filled quotes', async () => {
  const {element, data, reload} = await preview();
  const panels = ['market-sources','g3-strip','health-strip','fill-note'];
  for (const id of panels) assert.equal(element(id).hidden, true);
  const date = data.freshness.data_end;
  data.sources = {assets:[{label:'黄金',source:'A&B',symbol:'518880',raw_end_date:date,ffill_sessions:0}],
    has_ffill:false, g3_inputs:{gold_date:date,rate_date:date}};
  data.health = {calibrated:false,volatility_60d_pct:null,return_12m_pct:3,drawdown_pct:-2,note:'仅模型'};
  Object.assign(data.rev14.g3, {momentum_score:.5,momentum_6m_return_pct:8,momentum_6m_hurdle_pct:2,
    momentum_6m_pass:true,momentum_12m_return_pct:-1,momentum_12m_hurdle_pct:4,momentum_12m_pass:false,
    dgs2_minus_dff_pct:-1,dgs2_pct:3,dff_pct:4,fed_score:1,annualized_gold_volatility_pct:25,
    volatility_multiplier:.8,gold_usd:3000,gold_date:date,rate_date:date});
  await reload();
  assert.equal(element('fill-note').hidden, true);
  assert.match(element('market-sources').innerHTML,/A&amp;B.*当日对齐.*G3 外部输入/s);
  assert.match(element('g3-strip').innerHTML,/\+8.00%.*达标.*未达标.*触发.*0.80×/s);
  assert.match(element('health-strip').innerHTML,/阈值待审查 · 非交易信号.*—.*\+3.00%.*-2.00%/s);
  data.sources.has_ffill = true;
  data.sources.assets[0].ffill_sessions = 2;
  await reload();
  for (const id of panels) assert.equal(element(id).hidden, false);
  assert.match(element('market-sources').innerHTML,/向前填充 2 个交易日/);
  delete data.sources;
  delete data.health;
  delete data.rev14.g3.momentum_score;
  await reload();
  for (const id of panels) assert.equal(element(id).hidden, true);
});

test('Order distinguishes the neutral vote from an active reversal', async () => {
  const {element, data, reload} = await preview();
  data.authority.revision = 16;
  Object.assign(data.rev14.a2, {state:'neutral', vote_score:32, vote_days:20, growth_pct:100, value_pct:0});
  data.b0.state = 'neutral';
  await reload();
  assert.match(element('release-label').textContent, /Order · Rev16/);
  assert.match(element('sleeve-list').innerHTML, /20 日投票 \+32 · 成长/);
  assert.match(element('holding-weeks').textContent, /投票/);
  Object.assign(data.rev14.a2, {state:'value', vote_score:null, growth_pct:0, value_pct:100});
  data.b0.state = 'value';
  await reload();
  assert.match(element('sleeve-list').innerHTML, /反转优先 · 价值/);
  delete data.rev14.a2.vote_days;
  await reload();
  assert.match(element('refresh-feedback').textContent, /重新加载失败/);
});
