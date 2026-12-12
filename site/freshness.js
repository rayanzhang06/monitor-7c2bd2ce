(function (root) {
  function assessFreshness(data, calendar, now = new Date()) {
    const today = new Intl.DateTimeFormat('en-CA', {timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(now);
    const available = calendar && today <= calendar.valid_until;
    if (['weekly', 'weekly_baseline'].includes(data.publication?.mode)) {
      const weekly = data.weekly || data.rev14;
      const required = weekly?.target_date;
      const next = Date.parse(weekly?.next_weekly_update);
      const modelFresh = Boolean(available && required
        && now.getTime() < next && data.authority?.status === 'passed' && data.freshness?.status === 'passed'
        && data.freshness?.data_end === required);
      const accountFresh = modelFresh && data.account?.status === 'current' && data.account.valuation_date === required;
      return {required, modelFresh, accountFresh, modelOnSchedule:modelFresh, isFresh:modelFresh && accountFresh};
    }
    const completed = available ? calendar.closes.filter(item => Date.parse(item.close) <= now.getTime()) : [];
    const required = completed.at(-1)?.date || null;
    const captureAge = now.getTime() - Date.parse(data.account?.observed_at || '');
    const accountFresh = data.account?.status !== 'stale' && data.account?.valuation_date === required && captureAge >= 0 && captureAge <= 86400000;
    const modelFresh = Boolean(required) && data.authority?.status === 'passed' && data.freshness?.data_end === required;
    // Display SLA only: every completed close is due the next morning at 08:30 +08.
    // Do not change the production latest-completed-session gate above.
    const due = completed.filter(item => {
      const nextMorning = Date.parse(item.date + 'T00:30:00Z') + 86400000;
      return nextMorning <= now.getTime();
    }).at(-1)?.date || null;
    const modelOnSchedule = Boolean(due) && data.authority?.status === 'passed' && data.freshness?.data_end >= due;
    return {required, due, modelFresh, accountFresh, modelOnSchedule,
      modelOverdue:Boolean(due) && !modelOnSchedule, isFresh:modelFresh && accountFresh};
  }
  function rebalanceState(plan, snapshot, now = new Date()) {
    if (!plan) return 'missing';
    if (!['pending', 'satisfied'].includes(plan.status) || plan.holding_date !== plan.signal_date
        || !Number.isFinite(Date.parse(plan.confirmed_at)) || Date.parse(plan.confirmed_at) > now.getTime()
        || !Array.isArray(plan.rows) || !Array.isArray(snapshot.allocation?.items)) return 'invalid';
    const assets = new Set(snapshot.allocation.items.map(r => r.asset));
    if (!assets.size || plan.rows.some(row => !assets.delete(row.asset) || !Number.isFinite(row.amount))
        || assets.size || plan.rows.some(row => row.amount !== 0) !== (plan.status === 'pending')) return 'invalid';
    const expires = Date.parse(plan.valid_until);
    if (!Number.isFinite(expires) || expires <= Date.parse(plan.confirmed_at)) return 'invalid';
    if (now.getTime() >= expires) return 'expired';
    if (plan.run_id !== snapshot.authority?.run_id || plan.signal_date !== snapshot.freshness?.data_end
        || snapshot.freshness?.status !== 'passed' || snapshot.publication?.mode !== 'weekly') return 'model_changed';
    const account = snapshot.account;
    if ((account?.valuation_date && account.valuation_date > plan.holding_date)
        || Date.parse(account?.observed_at) > Date.parse(plan.confirmed_at)) return 'holding_changed';
    return plan.status;
  }
  root.assessFreshness = assessFreshness;
  root.rebalanceState = rebalanceState;
  if (typeof module !== 'undefined') module.exports = {assessFreshness, rebalanceState};
})(typeof window === 'undefined' ? globalThis : window);
