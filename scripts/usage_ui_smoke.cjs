// Run only with the local isolated fixture configured with a one-token ceiling.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { randomUUID } = require('node:crypto')
const path = require('node:path')
const api = 'http://127.0.0.1:8015/api/v1'

async function verify() {
  assert.equal(process.env.FUSION_TEST_USAGE_UI, 'isolated')
  const web = await chromium.launch({ headless:true, executablePath:process.env.FUSION_BROWSER ||
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe' })
  try {
    const page = await web.newPage({viewport:{width:1366,height:870}})
    page.setDefaultTimeout(12000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    const user = {username:'budget_' + randomUUID().slice(0,10), password:randomUUID()}
    const post = (url,body) => fetch(api+url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
    assert.ok((await post('/auth/register', user)).ok)
    const {access_token} = await (await post('/auth/login',user)).json()
    const usage = () => fetch(api+'/llm/usage',{headers:{Authorization:'Bearer '+access_token}}).then(r => r.json())
    const config = await usage()
    assert.equal(config.token_limit,1)
    assert.equal(config.mode,'live')
    await page.goto('http://127.0.0.1:5185/')
    await page.getByLabel('用户名',{exact:true}).fill(user.username)
    await page.getByLabel('密码',{exact:true}).fill(user.password)
    await page.getByRole('button',{name:'登录',exact:true}).click()
    await page.getByRole('button',{name:'运营协同',exact:true}).click()
    await page.locator('#op-brief').fill('写一篇 SC-PB27 的 FAQ')
    await page.getByRole('spinbutton').fill('1')
    await page.getByRole('button',{name:'生成协作计划',exact:true}).click()
    await page.getByText(/超出剩余 Token 预算/).first().waitFor()
    await page.getByRole('button',{name:'模型用量',exact:true}).click()
    await page.getByText('已拦截',{exact:true}).waitFor()
    await page.locator('.usage summary').click()
    const {reports} = await usage()
    assert.equal(reports[0].blocked,1)
    assert.equal(reports[0].total_tokens,0)
    assert.equal(reports[0].charged,0)
    assert.equal(reports[0].calls.length,1)
    await page.screenshot({path:path.join(__dirname,'../.runtime/gateway-tests/usage-ui.png'),fullPage:true})
    await page.setViewportSize({width:390,height:820})
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 2))
    assert.deepEqual(errors,[])
    console.log('Budget prevented generation; usage details, role rules and mobile width OK')
  } finally { await web.close() }
}

verify().catch(err => { console.error(err); process.exitCode=1 })
