import test from 'node:test';
import assert from 'node:assert/strict';
import {mock} from 'node:test';
import worker, {queueState} from './worker.mjs';
import {readFileSync} from 'node:fs';

const token = 'test-only';
const pin = {target_date_jst:'2026-12-31', validation_status:'verified', scope:'all',
  sha:'b'.repeat(40), published_at_utc:'2026-12-31T15:50:00Z',publication_run:{id:42,attempt:1}};

async function check({slot='16:17', ref, busy=false, status='completed', success=true,
                      expectedScope='rescue', dry=false, error=404, late=false, denied=false}={}) {
  const time = Date.parse('2026-12-31T'+slot+':00Z');
  const calls = [];
  mock.method(Date,'now',()=>late ? Date.parse('2026-12-31T20:35:00Z') : time);
  mock.method(globalThis,'fetch',async (url, options)=>{
    calls.push(url);
    assert.equal(options.redirect,'error');
    if (url.startsWith('https://raw.githubusercontent.com/')) {
      assert.ok(url.endsWith('/pickup/2026-12-31.json'));
      assert.equal(options.headers,undefined);
      return ref ? Response.json(ref) : new Response(null,{status:error});
    }
    assert.ok(url.startsWith('https://api.github.com/repos/NAKKENth/daily-news-collector/'));
    assert.equal(options.headers.Authorization,'Bearer '+token);
    if (url.endsWith('/jobs')) return Response.json({jobs:[{status,steps:[{
      name:'Publish Work reference',conclusion:success?'success':'failure',completed_at:'2026-12-31T16:00:00Z'}]}]});
    if (url.includes('/runs?')) return Response.json({workflow_runs:busy?[{status:'queued'}]:[]});
    assert.equal(options.method,'POST');
    assert.deepEqual(JSON.parse(options.body),{ref:'main',inputs:{scope:expectedScope,target_jst:'2026-12-31'}});
    assert.ok(url.endsWith('/collect.yml/dispatches'));
    return new Response(null,{status:denied?403:204});
  });
  try {
    const outcome = await worker.scheduled({scheduledTime:time},{GH_ACTIONS_TOKEN:token,DRY_RUN:dry?'1':'0'});
    assert.equal(calls.filter(u=>u.endsWith('/dispatches')).length,['dispatched','supplement-dispatched'].includes(outcome)?1:0);
    return outcome;
  } finally {mock.restoreAll();}
}

test('four rescue and three audit slots, including year boundary JST',async()=>{
  const cron=readFileSync(new URL('wrangler.toml',import.meta.url),'utf8');
  assert.match(cron,/\["17 16,17,19 \* \* \*", "10,40,55 20 \* \* \*", "5 21 \* \* \*"\]/);
  for(const slot of ['16:17','17:17','19:17','20:10'])
    assert.equal(await check({slot}),'dispatched');
  assert.equal(await check({slot:'18:17'}),'outside-window');
  assert.equal(await check({late:true}),'outside-window');
});
test('skip receipts, publishing, queued and dry-run',async()=>{
  assert.equal(await check({ref:pin}),'published');
  assert.equal(await check({ref:pin,status:'in_progress',success:false}),'publishing');
  assert.equal(await check({busy:true}),'busy');
  assert.equal(await check({dry:true}),'would-dispatch');
});
test('broken or stale references defer to runner verification',async()=>{
  assert.equal(await check({ref:pin,success:false}),'dispatched');
  assert.equal(await check({ref:{...pin,target_date_jst:'2026-12-30'}}),'dispatched');
  assert.equal(await check({ref:{}}),'dispatched');
});
test('network or permission failure stops without blind retries',async()=>{
  await assert.rejects(check({error:503}),/failed: 503/);
  await assert.rejects(check({denied:true}),/failed: 403/);
});
test('old queue may request a serialized recheck, but never cancel or stack a rescue',()=>{
  const target='2026-12-31', now=Date.parse(target+'T17:17:00Z');
  const queued={status:'queued',created_at:target+'T17:02:00Z'};
  assert.equal(queueState([queued],now,target),'stalled');
  assert.equal(queueState([queued],now-1,target),'busy');
  assert.equal(queueState([{...queued,status:'in_progress'}],now,target),'long-running');
  assert.equal(queueState([{...queued,display_title:'news / rescue / '+target}],now,target),'rescue-pending');
});
test('late checks never trigger another collection',async()=>{
  for (const slot of ['20:40','20:55']) {
    assert.equal(await check({slot}),'not-published:clear');
    assert.equal(await check({slot,ref:pin}),'published');
  }
});
test('06:05 submits only a delivery check and passes expiry warning without credential',async()=>{
  const time=Date.parse('2026-12-31T21:05:00Z');
  mock.method(Date,'now',()=>time);
  const sent=[];
  mock.method(globalThis,'fetch', async(url,options)=>{
    assert.ok(url.includes('/actions/workflows/news-health.yml/'));
    if (options.method==='GET')
      return Response.json({workflow_runs:[]},{headers:{'github-authentication-token-expiration':'2027-01-04T01:00:00Z'}});
    sent.push(JSON.parse(options.body));
    return new Response(null,{status:204});
  });
  try {
    assert.equal(await worker.scheduled({scheduledTime:time},{GH_ACTIONS_TOKEN:token}),'audit-dispatched');
    assert.deepEqual(sent,[{ref:'main',inputs:{target_jst:'2026-12-31',auth_warning:'expiring'}}]);
  } finally { mock.restoreAll(); }
});

test('only unresolved routes reopen before cutoff, never read-only slots',async()=>{
  const ref={...pin,generated_at_utc:'2026-12-31T16:18:00Z',recheck:{urgent:1,pending:2}};
  for(const slot of ['17:17','19:17','20:10'])
    assert.equal(await check({slot,ref,expectedScope:'supplement'}),'supplement-dispatched');
  for(const slot of ['16:17','20:40','20:55'])
    assert.equal(await check({slot,ref}),'published');
  assert.equal(await check({slot:'17:17',ref:{...ref,recheck:{urgent:0,pending:1}}}),'published');
  assert.equal(await check({slot:'17:17',ref:{...ref,generated_at_utc:'2026-12-31T17:09:00Z'}}),'published');
  assert.equal(await check({slot:'19:17',ref,busy:true}),'busy');
  assert.equal(await check({slot:'19:17',ref,dry:true}),'would-supplement');
});

test('a missing expiry header does not create a false expiry alert',async()=>{
  const time=Date.parse('2026-12-31T21:05:00Z');
  mock.method(Date,'now',()=>time);
  const warnings=[];
  mock.method(globalThis,'fetch', async(url,options)=>{
    if (options.method==='GET') return Response.json({workflow_runs:[]});
    warnings.push(JSON.parse(options.body).inputs.auth_warning);
    return new Response(null,{status:204});
  });
  try {
    assert.equal(await worker.scheduled({scheduledTime:time},{GH_ACTIONS_TOKEN:token}),'audit-dispatched');
    assert.deepEqual(warnings,['none']);
  } finally { mock.restoreAll(); }
});
