const puppeteer = require('puppeteer-core');
const lines = require('node:readline').createInterface({input:process.stdin})[Symbol.asyncIterator]();
const send = data => process.stdout.write(JSON.stringify(data)+'\n');
async function receive() {
  const line = await lines.next();
  if (line.done) throw Error('closed');
  return JSON.parse(line.value);
}
(async () => {
  const {url} = await receive();
  const browser = await puppeteer.launch({
    executablePath:'/usr/bin/chromium', headless:true, pipe:true,
    args:['--no-sandbox','--disable-dev-shm-usage','--disable-gpu','--disable-background-networking',
          '--disable-extensions','--disable-crash-reporter','--no-zygote','--renderer-process-limit=1']
  });
  const page = await browser.newPage();
  await page.setBypassServiceWorker(true);
  await page.setRequestInterception(true);
  let queue = Promise.resolve();
  let first = true;
  page.on('request', req => {
    const type = req.resourceType();
    if (req.method() !== 'GET' || !['document','script','fetch','xhr','stylesheet'].includes(type)
        || (type === 'document' && !first) || new URL(req.url()).origin !== new URL(url).origin)
      return void req.abort().catch(()=>{});
    first = false;
    queue = queue.then(async () => {
      send({request:req.url(), type});
      const reply = await receive();
      if (!reply.body) return req.abort();
      return req.respond({status:200,contentType:reply.mime+'; charset=utf-8',body:reply.body});
    }).catch(()=>req.abort().catch(()=>{}));
  });
  await page.goto(url,{waitUntil:'domcontentloaded',timeout:22000});
  await page.waitForNetworkIdle({idleTime:1000,timeout:3500}).catch(()=>{});
  const text = await page.evaluate(()=>document.body.innerText.slice(0,8000));
  await browser.close();
  send({text});
  process.exit(0);
})().catch(e=>{console.error(e.message.slice(0,300));process.exit(1)});
