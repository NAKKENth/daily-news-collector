// Scheduled only. All authenticated requests use a fixed GitHub API origin.
const api = 'https://api.github.com/repos/NAKKENth/daily-news-collector';
const workflow = '/actions/workflows/collect.yml';
const slots = ['16:17','17:17','19:17','20:10']; // 01:17, 02:17, 04:17, 05:10 JST

const checks = ['20:40','20:55','21:05']; // observe only, then audit

export function queueState(runs, now, target) {
  const active = runs.filter(r=>r.status!=='completed');
  if (!active.length) return 'clear';
  const age = r => now - Date.parse(r.created_at);
  if (active.some(r=>r.status==='in_progress'))
    return active.some(r=>r.status==='in_progress' && age(r)>=900000) ? 'long-running' : 'running';
  if (active.some(r=>r.display_title==='news / rescue / '+target)) return 'rescue-pending';
  if (active.every(r=>['pending','queued','waiting','requested'].includes(r.status) && age(r)>=900000))
    return 'stalled';
  return 'busy';
}

async function monitor(scheduled, now, env, request) {
  const stamp = new Date(scheduled).toISOString();
  const target = stamp.slice(0, 10); // These four UTC slots fall on the news date.
  const deadline = Date.parse(target + 'T20:35:00Z');
  const slot = stamp.slice(11,16);
  const audit = checks.includes(slot);
  if (now < scheduled || (!audit && (!slots.includes(slot) || now >= deadline))
      || (audit && now - scheduled > 30*60000))
    return 'outside-window';
  if (!env.GH_ACTIONS_TOKEN) throw Error('Missing GH_ACTIONS_TOKEN');

  let expiry = null;
  async function github(path, method='GET', body) {
    const headers = {
      'User-Agent': 'daily-news-watchdog', 'Accept': 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2026-03-10', 'Authorization': 'Bearer ' + env.GH_ACTIONS_TOKEN
    };
    if (body) headers['Content-Type'] = 'application/json';
    const response = await request(api + path, {method, headers, redirect:'error',
      body: body ? JSON.stringify(body) : undefined, signal:AbortSignal.timeout(12000)});
    if (!response.ok) throw Error('GitHub ' + method + ' failed: ' + response.status);
    const expires = Date.parse(response.headers.get('github-authentication-token-expiration'));
    if (Number.isFinite(expires)) expiry = expires;
    return method === 'GET' ? response.json() : null;
  }

  if (slot==='21:05') {
    // Audit even if the raw reference endpoint is unavailable.
    const path='/actions/workflows/news-health.yml';
    const recent=await github(path+'/runs?event=workflow_dispatch&per_page=10');
    if (recent.workflow_runs.some(r=>r.display_title==='delivery / workflow_dispatch / '+target))
      return 'audit-requested';
    if (env.DRY_RUN==='1') return 'would-audit';
    const warning=expiry !== null && Number(expiry)-now <= 7*86400000 ? 'expiring' : 'none';
    await github(path+'/dispatches','POST',{ref:'main',inputs:{target_jst:target,auth_warning:warning}});
    return 'audit-dispatched';
  }
  // Public repository. Never forward the Actions token to raw content hosts.
  let supplement = false;
  const raw = await request('https://raw.githubusercontent.com/NAKKENth/daily-news-collector/work-reference/data/work/pickup/' + target + '.json',
    {redirect:'error', cache:'no-store', signal:AbortSignal.timeout(12000)});
  if (raw.ok) {
    const pin = await raw.json().catch(() => null);
    const receipt = pin?.publication_run;
    if (pin?.target_date_jst === target && pin.validation_status === 'verified'
        && ['all','core'].includes(pin.scope) && /^[a-f0-9]{40}$/.test(pin.sha)
        && Date.parse(pin.published_at_utc) <= Date.parse(target+'T20:45:00Z')
        && Number.isSafeInteger(receipt?.id) && Number.isSafeInteger(receipt.attempt)) {
      const jobs = await github('/actions/runs/'+receipt.id+'/attempts/'+receipt.attempt+'/jobs');
      if (jobs.jobs.some(job => job.steps?.some(step => step.name === 'Publish Work reference'
          && step.conclusion === 'success' && Date.parse(step.completed_at) < Date.parse(target+'T21:00:00Z'))))
      {
        const gaps = slot === '17:17' ? pin.recheck?.urgent : pin.recheck?.pending;
        if (audit || slot === '16:17' || !(gaps > 0)
            || now - Date.parse(pin.generated_at_utc) < 30*60000) return 'published';
        supplement = true;
      } else if (jobs.jobs.some(job => job.status !== 'completed')) return 'publishing';
    }
  } else if (raw.status !== 404) {
    throw Error('Reference check failed: '+raw.status);
  }

  const runs = await github(workflow + '/runs?branch=main&per_page=50');
  const state=queueState(runs.workflow_runs,now,target);
  if (audit) return 'not-published:'+state;
  if (state!=='clear' && state!=='stalled') return state;
  if (state==='stalled') console.warn('Queue delayed >=15 minutes. Serialized recheck requested');
  if (supplement) {
    if (state !== 'clear') return 'supplement-busy';
    if (env.DRY_RUN === '1') return 'would-supplement';
    await github(workflow+'/dispatches','POST',{ref:'main',inputs:{scope:'supplement',target_jst:target}});
    return 'supplement-dispatched';
  }
  if (env.DRY_RUN === '1') return 'would-dispatch';
  await github(workflow+'/dispatches', 'POST', {ref:'main', inputs:{scope:'rescue',target_jst:target}});
  return 'dispatched';
}

export default {
  async scheduled(event, env) {
    const result = await monitor(event.scheduledTime, Date.now(), env, fetch);
    console.log('News watchdog', new Date(event.scheduledTime).toISOString(), result);
    return result;
  }
};
