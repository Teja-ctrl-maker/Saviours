// Run with playwright-core available through NODE_PATH and a running local server.
const {chromium}=require('playwright-core');
const assert=require('node:assert/strict');
const test=require('node:test');
test('risk explorer supports evidence lookup and mobile search',async()=>{
 const browser=await chromium.launch({channel:'msedge'});
 try{
 const page=await browser.newPage();
 page.setDefaultTimeout(6000);
 const errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto('http://127.0.0.1:8794/');
 await page.click('a[href="/intelligence"]');
 await page.waitForSelector('#report:visible');
 assert.match(await page.innerText('#forecasts'),/Demand/);
 await page.fill('#question','contract');
 await page.click('#ask button');
 await page.waitForFunction(()=>document.querySelector('#answer').textContent.includes('§'));
 await page.setViewportSize({width:390,height:844});
 await page.fill('#terms','SIM-000010');
 await page.click('#find button');
 await page.waitForFunction(()=>document.querySelector('#meta').textContent.includes('SIM-000010'));
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 const notice=(await (await page.request.get('http://127.0.0.1:8794/api/intelligence/SIM-000010')).json()).notice;
 await page.goto('http://127.0.0.1:8794/');
 await page.click('.nav[data-page="new"]');
 await page.click('#noticeReplay summary');
 await page.click('#loadNotice');
 await page.waitForFunction(()=>document.querySelector('#sampleBody').value.includes('HIST-058219'));
 const example=await page.inputValue('#sampleBody');
 for(const [eta,expected] of [['2027-01-01','42,000.00'],['2027-01-04','45,000.00'],['2026-12-29','0.00']]){
  await page.fill('#sampleBody',example.replace('2027-01-01',eta));
  await page.click('#recalculate');
  await page.waitForFunction(x=>document.querySelector('#impactPreview').textContent.includes('Gross exposure ₹'+x),expected);
  const preview=await page.innerText('#impactPreview');
  assert.match(preview,/Unsent draft/);
  if(eta==='2027-01-01'){
   await page.click('#saveScreen');
   await page.waitForFunction(()=>document.querySelector('#matchStatus').textContent.startsWith('Saved '));
   const id=(await page.innerText('#matchStatus')).split(' ')[1];
   const saved=await (await page.request.get('http://127.0.0.1:8794/api/v1/incidents/'+id)).json();
   assert.equal(saved.assessment.quote_review.spend_paise,1693001);
   assert.equal(saved.execution_allowed,false);
   console.log('Synthetic incident',id,saved.status);
  }
  if(eta==='2026-12-29')assert.match(preview,/NO_SHORTAGE/);
  else {assert.match(preview,/SUP-0344/);assert.match(preview,/16,930.01/)}
 }
 for(const value of [example.replace('210 kg','10 kg'),example.replace('MAT-0002','MAT-0003')]){
  await page.fill('#sampleBody',value);
  await page.click('#recalculate');
  await page.waitForFunction(()=>document.querySelector('#impactPreview').textContent.includes('Only the arrival date'));
 }
 await page.fill('#sampleBody',notice+' altered');
 await page.click('#matchNotice');
 await page.waitForFunction(()=>document.querySelector('#matchStatus').textContent.includes('differs'));
 await page.fill('#sampleBody',notice);
 await page.click('#matchNotice');
 await page.waitForURL('**/intelligence?po=SIM-000010');
 await page.waitForFunction(()=>document.querySelector('#meta').textContent.includes('SIM-000010'));
 assert.deepEqual(errors,[]);
 }finally{await browser.close()}
});
