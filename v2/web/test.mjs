import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'
const browser=await chromium.launch({channel:'chrome',headless:true})
const page=await browser.newPage({viewport:{width:1440,height:900},acceptDownloads:true})
page.setDefaultTimeout(6000)
const errors=[]
page.on('pageerror',e=>errors.push(e.message))
page.on('response',r=>{if (r.status()>=400&&r.url().includes('/api/')) errors.push([r.url(),r.status()])})
const btn=name=>page.getByRole('button',{name,exact:true})
const click=name=>btn(name).click()
const nav=name=>page.locator('nav').getByRole('button',{name,exact:true}).click()
const snap=async name=>{await page.waitForLoadState('networkidle');await page.screenshot({path:`../.work/${name}.png`,fullPage:true})}
const hidden=()=>btn('关闭').waitFor({state:'hidden'})
async function layout(view){
 for(const [width,height] of [[1366,768],[1024,680],[820,900],[390,844],[1440,900]]) {
   await page.setViewportSize({width,height})
   await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))))
   assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <=innerWidth),`overflow ${width} / ${view}`)
   if(width===390)await snap('mobile-'+view)
   if(width>930&&view==='review'){
     const photo=await page.locator('.picture').boundingBox(),source=await page.locator('.source').boundingBox()
     const b=await page.getByLabel('B 文本').boundingBox()
     assert.ok(photo.height>height/2&&photo.x+photo.width<=source.x&&b.y+b.height<=height&&b.height>=32,JSON.stringify({view,width,photo,b}))
   }
 }
 await snap(view)
}
try{
 await page.goto(process.argv[2]);await btn('打开样例').waitFor();await layout('empty')
 await click('浏览示例 · 午后静物');await btn('查看 晨光里的蓝杯.png').waitFor();await layout('gallery')
 await page.getByLabel('搜索').fill('台灯');assert.equal(await page.locator('.frame').count(),2)
 assert.equal(await page.locator('.scope-bar').count(),0)
 const lamp=page.getByLabel('选择 落日台灯.png')
 await lamp.click();await page.getByText(/已选 1 \/ 9/).waitFor();assert.ok(await lamp.isChecked())
 await page.getByLabel('搜索').fill('甜橙');await page.getByText(/隐藏 1/).waitFor()
 await click('全选本批');await page.locator('.scope-bar').waitFor({state:'hidden'})
 await page.getByLabel('搜索').fill('');await click('查看 晨光里的蓝杯.png');await layout('review')
 await click('标注框 2');await click('大图');await page.locator('dialog .picture img').waitFor();await click('关闭')
 await page.getByRole('button',{name:/待核对 2/}).click();assert.equal(await page.locator('.tile').count(),2)
 await nav('对话');await layout('chat');await nav('Graph');await page.locator('.gr-node').first().waitFor();await layout('graph')
 await page.locator('.gr-output').last().click();await click('B 参数');await page.getByLabel('总数上限').fill('2');await click('应用并重算');await hidden()
 await nav('工作台');await snap('recent');await click('打开样例');await click('查看 01-boat.png')
 const a=page.getByLabel('A 文本');await a.waitFor();assert.equal(await a.inputValue(),'纸船, 石桥, 夜景');await snap('desktop')
 await nav('对话');await page.getByLabel('助手指令').fill('第二套只取一张');await click('发送')
 await page.locator('.turns .assistant').first().waitFor();await snap('turn');await click('看样片与差异')
 assert.equal(await a.inputValue(),'纸船, 石桥, 夜景');await click('冻结交付');await click('确认冻结');await btn('下载 ZIP').waitFor();await snap('freeze')
 const [dl]=await Promise.all([page.waitForEvent('download'),click('下载 ZIP')]);await dl.saveAs('../.work/browser-download.zip')
 await click('关闭');await page.reload();await a.waitFor();await click('查看 02-tea.png');await a.fill('茶碗');await click('保存修改');await btn('保存修改').waitFor({state:'hidden'})
 await page.reload();await a.waitFor();assert.equal(await a.inputValue(),'茶碗')
 await nav('图库');await click('导入');const img=await page.locator('.frame img').first().getAttribute('src');const bytes=await (await page.request.get(process.argv[2]+img)).body()
 await page.locator('input[type=file]').first().setInputFiles([{name:'03-flowers.webp',mimeType:'image/webp',buffer:bytes},{name:'03-flowers.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify({annotations:[{kind:'entity',text:'花束, 逆光'}]}))}])
 await click('创建任务');await hidden();await click('查看 03-flowers.webp');assert.equal(await a.inputValue(),'花束, 逆光')
 await click('用量记录');await page.locator('.event').first().waitFor();await click('关闭');await click('连接设置');await page.getByLabel('切换规划连接').selectOption('off');await click('保存连接');await hidden()
 assert.deepEqual(errors,[]);console.log('Chrome: 5 sizes × 5 views, selection, graph, ask, ZIP, reload, edit, import, usage & settings OK')
}catch(e){console.log(errors,(await page.locator('body').innerText()).slice(0,500)); await snap('error');throw e}finally{await browser.close()}
