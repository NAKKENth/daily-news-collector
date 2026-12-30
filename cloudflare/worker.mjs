// Scheduled only. All authenticated requests use a fixed GitHub API origin.
const api = 'https://api.github.com/repos/NAKKENth/daily-news-collector';
const workflow = '/actions/workflows/collect.yml';
const slots = ['16:17','17:17','19:17','20:10']; // 01:17, 02:17, 04:17, 05:10 JST

async function monitor(scheduled, now, env, request) {
  const stamp = new Date(scheduled).toISOString();
  const target = stamp.slice(0, 10); // These four UTC slots fall on the news date.
  const deadline = Date.parse(target + 'T20:35:00Z');
  if (!slots.includes(stamp.slice(11,16)) || now < scheduled || now >= deadline)
    return 'outside-window';
  if (!env.GH_ACTIONS_TOKEN) throw Error('Missing GH_ACTIONS_TOKEN');

  async function github(path, method='GET', body) {
    const headers = {
      'User-Agent': 'daily-news-watchdog', 'Accept': 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2026-03-10', 'Authorization': 'Bearer ' + env.GH_ACTIONS_TOKEN
    };
    if (body) headers['Content-Type'] = 'application/json';
    const response = await request(api + path, {method, headers, redirect:'error',
      body: body ? JSON.stringify(body) : undefined, signal:AbortSignal.timeout(12000)});
    if (!response.ok) throw Error('GitHub ' + method + ' failed: ' + response.status);
    return method === 'GET' ? response.json() : null;
  }

  // Public repository. Never forward the Actions token to raw content hosts.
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
        return 'published';
      if (jobs.jobs.some(job => job.status !== 'completed')) return 'publishing';
    }
  } else if (raw.status !== 404) {
    throw Error('Reference check failed: '+raw.status);
  }

  const runs = await github(workflow + '/runs?branch=main&per_page=10');
  if (runs.workflow_runs.some(run => run.status !== 'completed')) return 'busy';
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
