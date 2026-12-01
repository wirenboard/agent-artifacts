// Use a recorded Workspace fixture from tests/browser/version-history-fixture.py.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright-core');
const fixture = JSON.parse(fs.readFileSync(process.env.FIXTURE_JSON));
const origin = 'https://app.example';
const assets = path.join(__dirname, '../../src/agent_artifacts/static');
const read = record => Buffer.from(record.body, 'base64');
const old = fixture.old.split('/').at(-1);
const latest = fixture.latest.split('/').at(-1);
const stable = fixture.stable;
const oldPage = read(fixture.records[stable]).toString().replaceAll(latest, old);
const commentsPath = stable + '/comments';
const baseComments = JSON.parse(read(fixture.records[commentsPath]));
const answered = baseComments.find(c => c.n === 1);
assert.equal(answered.agent, 'wrote');
const now = new Date().toISOString();
const saved = [
  {id:'accept', kind:'accept', of:1, accept_replies:answered.replies.filter(r=>r.agent).length,
    author:'Reviewer', created_at:now, updated_at:now},
  {id:'pin', kind:'comment', text:'Saved version-specific draft', anchor:{type:'element',selector:'#spot',text:'Old version',x:.3,y:.1},
    version:old, author:'Reviewer', created_at:now, updated_at:now},
];

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROME || '/usr/bin/google-chrome'});
  try {
    for (const width of [320,1280]) for (const colorScheme of ['light','dark']) for (const text of ['normal','larger']) {
      const phone = width === 320;
      const ctx = await browser.newContext({viewport:{width,height:820},colorScheme,isMobile:phone,hasTouch:phone});
      try {
        let newerReply = false;
        const writes = [], errors = [];
        await ctx.addInitScript(({origin,text}) => {
          if (window === top && self.origin === origin) localStorage.setItem('agent-artifacts:text-size',text);
        }, {origin,text});
        await ctx.route('**/*', route => {
          const req = route.request(), url = new URL(req.url());
          assert.equal(url.origin,origin);
          if (req.method() !== 'GET') { writes.push(req.method()); return route.abort(); }
          if (url.pathname.startsWith('/static/')) return route.fulfill({path:path.join(assets,path.basename(url.pathname))});
          if (url.pathname === stable + '/drafts') return route.fulfill({json:saved});
          if (url.pathname === commentsPath) {
            const additional = {author:'agent', agent:true, text:'A newer result', created_at:now};
            const comments = newerReply ? baseComments.map(c => c.n === 1 ? {...c,replies:[...c.replies,additional]} : c) : baseComments;
            return route.fulfill({headers:fixture.records[commentsPath].headers,json:comments});
          }
          const record = fixture.records[url.pathname];
          if (url.pathname === stable && req.isNavigationRequest()) return route.fulfill({headers:record.headers,body:oldPage});
          if (record) return route.fulfill({headers:record.headers,body:read(record)});
          return route.fulfill({status:404});
        });
        const page = await ctx.newPage();
        page.on('pageerror',error=>errors.push(error.message));
        await page.goto(origin+stable);
        const frame = page.frameLocator('#frame');
        await frame.getByText('Old version',{exact:true}).waitFor();
        const sheet = page.locator('#comments');
        await page.locator(phone?'#strip-text':'#comments-toggle').click();
        await sheet.getByText('Saved version-specific draft',{exact:true}).waitFor();
        await sheet.getByText('✓ Accept',{exact:true}).first().waitFor();
        await sheet.getByRole('button',{name:'Review drafts · 2',exact:true}).click();
        const note = sheet.getByRole('textbox',{name:'General comment, optional'});
        await note.fill('Keep this private text');
        await page.getByRole('button',{name:'Show',exact:true}).press('Enter');
        await frame.getByText('New version',{exact:true}).waitFor();
        assert.equal(await note.inputValue(),'Keep this private text');
        assert.equal(ctx.pages().length,1);
        assert.equal(page.url(),origin+stable);
        assert.equal(await page.locator('#toast.error').isVisible(),false);
        await sheet.getByRole('button',{name:'Back',exact:true}).click();
        await sheet.getByText(/pinned on another version/i).waitFor();
        await sheet.getByText('✓ Accept',{exact:true}).first().waitFor();
        if(process.env.SHOTS && colorScheme==='dark' && text==='larger')
          await page.screenshot({path:path.join(process.env.SHOTS,`show-${width}.png`),animations:'disabled'});
        newerReply = true;
        await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
        const oldDecision = sheet.getByText('Agent replied again',{exact:true});
        await oldDecision.waitFor();
        await oldDecision.click();
        await sheet.getByText('Accept drafted for this reply',{exact:true}).waitFor();
        await sheet.getByText('A newer result',{exact:true}).waitFor();
        assert.deepEqual(writes,[]);
        assert.deepEqual(errors,[]);
        console.log(`${width}px ${colorScheme} ${text}: Show keeps typed text, preserves drafts and flags an earlier Accept`);
      } finally { await ctx.close(); }
    }
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
